#include <array>
#include <optional>
#include "project_lock.hpp"
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <csignal>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <sys/wait.h>
#include <unistd.h>

#include "drc_fingerprint.hpp"
#include "eda_cli.hpp"
#include "json.hpp"
#include "process_timeout.hpp"

namespace {

namespace fs = std::filesystem;
using json = nlohmann::json;

volatile std::sig_atomic_t g_interruption_signal = 0;

void handle_interruption(int signal_number) {
    g_interruption_signal = signal_number;
}

bool interruption_requested() {
    return g_interruption_signal != 0;
}

struct Arguments {
    std::string cli = eda_fixer::default_eda_cli();
    std::string session;
    std::string project_id;
    std::string schematic;
    std::string page;
    std::string plan;
    std::string project_path;
    std::string snapshot_root;
    std::string rescue;
    std::string recover_transaction;
    bool apply = false;
    bool keep_server = false;
};

struct ProcessResult {
    int exit_code = -1;
    std::string raw;
    json value;
};

constexpr int kTimeoutExitCode = 124;

void usage() {
    std::cout
        << "Usage:\n"
        << "  safe-run --plan APPROVED_JSON --session ID \\\n"
        << "           --project-id ID --schematic NAME --page NAME \\\n"
        << "           --project-path DIR --snapshot-root DIR \\\n"
        << "           --rescue DIR [--apply] [--keep-server] "
        << "[--cli PATH]\n"
          << "  safe-run --recover-transaction TRANSACTION_JSON\n";
}

bool read_argument(int argc, char** argv, int& index,
                   std::string& destination) {
    if (index + 1 >= argc) {
        return false;
    }
    destination = argv[++index];
    return true;
}

int fail(const std::string& message) {
    std::cerr << message << '\n';
    return 1;
}

fs::path executable_directory() {
    std::error_code error;
    const fs::path executable = fs::read_symlink("/proc/self/exe", error);
    return error ? fs::current_path() : executable.parent_path();
}

bool drain_pipe(int descriptor, std::string& output) {
    std::array<char, 4096> buffer{};
    while (true) {
        const ssize_t count =
            read(descriptor, buffer.data(), buffer.size());
        if (count > 0) {
            output.append(buffer.data(),
                          static_cast<std::size_t>(count));
            continue;
        }
        if (count == 0) {
            return true;
        }
        if (errno == EINTR) {
            continue;
        }
        if (errno == EAGAIN || errno == EWOULDBLOCK) {
            return false;
        }
        return true;
    }
}

void try_reap(pid_t pid, int& status, bool& reaped) {
    if (reaped) {
        return;
    }
    pid_t waited = 0;
    do {
        waited = waitpid(pid, &status, WNOHANG);
    } while (waited < 0 && errno == EINTR);
    if (waited == pid) {
        reaped = true;
    }
}

void signal_process_group(pid_t pid, int signal_number) {
    if (kill(-pid, signal_number) != 0) {
        kill(pid, signal_number);
    }
}

void terminate_child(pid_t pid, int& status, bool& reaped) {
    signal_process_group(pid, SIGTERM);
    const auto grace_deadline =
        std::chrono::steady_clock::now() + std::chrono::seconds(2);
    while (!reaped &&
           std::chrono::steady_clock::now() < grace_deadline) {
        try_reap(pid, status, reaped);
        if (!reaped) {
            std::this_thread::sleep_for(
                std::chrono::milliseconds(50));
        }
    }
    if (!reaped) {
        signal_process_group(pid, SIGKILL);
        while (!reaped) {
            const pid_t waited = waitpid(pid, &status, 0);
            if (waited == pid) {
                reaped = true;
            } else if (waited < 0 && errno != EINTR) {
                break;
            }
        }
    }
}

ProcessResult run_command(const fs::path& executable,
                          const std::vector<std::string>& arguments,
                          bool parse_json,
                          bool honor_interruption = true) {
    ProcessResult result;
    if (honor_interruption && interruption_requested()) {
        result.raw = "interrupted before starting subprocess\n";
        result.exit_code =
            128 + static_cast<int>(g_interruption_signal);
        return result;
    }

    int output_pipe[2] = {-1, -1};
    if (pipe(output_pipe) != 0) {
        result.raw = "pipe failed";
        return result;
    }

    const std::string executable_path = executable.string();
    std::vector<char*> child_arguments;
    child_arguments.reserve(arguments.size() + 2);
    child_arguments.push_back(
        const_cast<char*>(executable_path.c_str()));
    for (const std::string& argument : arguments) {
        child_arguments.push_back(
            const_cast<char*>(argument.c_str()));
    }
    child_arguments.push_back(nullptr);

    const pid_t child = fork();
    if (child < 0) {
        close(output_pipe[0]);
        close(output_pipe[1]);
        result.raw = "fork failed";
        return result;
    }
    if (child == 0) {
        setpgid(0, 0);
        std::signal(SIGINT, SIG_DFL);
        std::signal(SIGTERM, SIG_DFL);
        std::signal(SIGPIPE, SIG_DFL);
        close(output_pipe[0]);
        dup2(output_pipe[1], STDOUT_FILENO);
        dup2(output_pipe[1], STDERR_FILENO);
        if (output_pipe[1] > STDERR_FILENO) {
            close(output_pipe[1]);
        }
        execvp(executable_path.c_str(), child_arguments.data());
        const char* message =
            "exec failed for requested subprocess\n";
        write(STDERR_FILENO, message, std::strlen(message));
        _exit(127);
    }

    close(output_pipe[1]);
    setpgid(child, child);
    const int flags = fcntl(output_pipe[0], F_GETFL, 0);
    if (flags >= 0) {
        fcntl(output_pipe[0], F_SETFL, flags | O_NONBLOCK);
    }

    const int timeout_seconds =
        eda_fixer::subprocess_timeout_seconds();
    const auto started = std::chrono::steady_clock::now();
    const auto timeout_deadline =
        started + std::chrono::seconds(timeout_seconds);
    std::chrono::steady_clock::time_point child_exit_time{};
    bool child_exit_seen = false;
    int status = 0;
    bool reaped = false;
    bool output_closed = false;
    bool interrupted = false;
    bool timed_out = false;

    while (true) {
        if (!output_closed) {
            pollfd item{};
            item.fd = output_pipe[0];
            item.events = POLLIN | POLLHUP;
            const int ready = poll(&item, 1, 100);
            if (ready > 0 &&
                (item.revents & (POLLIN | POLLHUP | POLLERR)) != 0) {
                output_closed = drain_pipe(output_pipe[0], result.raw);
            }
        } else {
            std::this_thread::sleep_for(
                std::chrono::milliseconds(50));
        }

        try_reap(child, status, reaped);
        const auto now = std::chrono::steady_clock::now();
        if (reaped && output_closed) {
            break;
        }
        if (reaped) {
            if (!child_exit_seen) {
                child_exit_time = now;
                child_exit_seen = true;
            } else if (now - child_exit_time >=
                       std::chrono::milliseconds(250)) {
                break;
            }
        }
        if (!interrupted && honor_interruption &&
            interruption_requested()) {
            interrupted = true;
            break;
        }
        if (now >= timeout_deadline) {
            timed_out = true;
            break;
        }
    }

    if (interrupted || timed_out) {
        terminate_child(child, status, reaped);
    }
    close(output_pipe[0]);

    if (interrupted) {
        result.exit_code =
            128 + static_cast<int>(g_interruption_signal);
    } else if (timed_out) {
        result.exit_code = kTimeoutExitCode;
        std::cerr << "[safe-run] subprocess timed out after "
                  << timeout_seconds << "s: "
                  << executable.filename().string() << '\n';
    } else if (WIFEXITED(status)) {
        result.exit_code = WEXITSTATUS(status);
    } else if (WIFSIGNALED(status)) {
        result.exit_code = 128 + WTERMSIG(status);
    } else {
        result.exit_code = 1;
    }

    if (parse_json) {
        const std::size_t start = result.raw.find('{');
        const std::size_t end = result.raw.rfind('}');
        if (start != std::string::npos && end != std::string::npos &&
            end >= start) {
            try {
                result.value =
                    json::parse(result.raw.substr(start, end - start + 1));
            } catch (const std::exception&) {
                result.value = nullptr;
            }
        }
    }
    return result;
}

ProcessResult run_tool(const std::string& name,
                       const std::vector<std::string>& arguments,
                       bool honor_interruption = true) {
    return run_command(executable_directory() / name, arguments, true,
                       honor_interruption);
}

std::size_t drc_count(const json& result) {
    if (!result.contains("afterDrc") || !result["afterDrc"].is_array()) {
        return static_cast<std::size_t>(-1);
    }
    return result["afterDrc"].size();
}

std::map<std::string, json> fingerprint_map(const json& drc) {
    std::map<std::string, json> result;
    if (!drc.is_array()) {
        return result;
    }
    for (const json& item : drc) {
        result[eda_fixer::drc_fingerprint(item)] = item;
    }
    return result;
}

std::set<std::string> drc_primitive_ids(const json& item) {
    std::set<std::string> result;
    if (!item.contains("primitives") || !item["primitives"].is_array()) {
        return result;
    }
    for (const json& primitive : item["primitives"]) {
        const std::string id =
            primitive.value("primitiveId", std::string{});
        if (!id.empty()) {
            result.insert(id);
        }
    }
    return result;
}

std::set<std::string> drc_sheet_ids(const json& item) {
    std::set<std::string> result;
    if (!item.contains("primitives") || !item["primitives"].is_array()) {
        return result;
    }
    for (const json& primitive : item["primitives"]) {
        const std::string sheet =
            primitive.value("sheet", std::string{});
        if (!sheet.empty()) {
            result.insert(sheet);
        }
    }
    return result;
}

bool is_group_reduction(
    const json& after_item,
    const json& before_item) {
    if (after_item.value("rule", std::string{}) !=
        before_item.value("rule", std::string{})) {
        return false;
    }
    if (after_item.value("net", std::string{}) !=
        before_item.value("net", std::string{})) {
        return false;
    }
    if (drc_sheet_ids(after_item) != drc_sheet_ids(before_item)) {
        return false;
    }
    const auto after_ids = drc_primitive_ids(after_item);
    const auto before_ids = drc_primitive_ids(before_item);
    if (after_ids.empty() || before_ids.size() <= after_ids.size()) {
        return false;
    }
    for (const std::string& id : after_ids) {
        if (before_ids.count(id) == 0) {
            return false;
        }
    }
    return true;
}

bool contains_target_primitive(const std::map<std::string, json>& drc,
                               const std::string& target_id) {
    for (const auto& entry : drc) {
        if (!entry.second.contains("primitives") ||
            !entry.second["primitives"].is_array()) {
            continue;
        }
        for (const json& primitive : entry.second["primitives"]) {
            if (primitive.value("primitiveId", std::string{}) == target_id) {
                return true;
            }
        }
    }
    return false;
}

long long unix_now() {
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch())
        .count();
}

std::string action_signature(const json& action) {
    return action.value("code", std::string{}) + "|" +
           action.value("selectedAction", std::string{}) + "|" +
           action.value("fingerprint", std::string{}) + "|" +
           action.value("targetNet", std::string{}) + "|" +
           action.value("property", std::string{}) + "|" +
           action.value("propertyValue", std::string{});
}

json read_json_object(const fs::path& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return json::object();
    }
    json value;
    input >> value;
    return value.is_object() ? value : json::object();
}

bool write_json_atomic(
    const fs::path& path,
    const json& value,
    std::string& error
) {
    error.clear();
    std::error_code filesystem_error;
    const fs::path parent = path.parent_path();
    if (!parent.empty()) {
        fs::create_directories(parent, filesystem_error);
        if (filesystem_error) {
            error = "cannot create parent directory: " +
                    filesystem_error.message();
            return false;
        }
    }

    const fs::path temporary =
        path.string() + ".tmp." +
        std::to_string(static_cast<long long>(getpid()));
    {
        std::ofstream output(
            temporary, std::ios::binary | std::ios::trunc);
        if (!output) {
            error = "cannot open temporary file";
            return false;
        }
        output << value.dump(2) << '\n';
        output.flush();
        if (!output) {
            output.close();
            fs::remove(temporary, filesystem_error);
            error = "cannot write temporary file";
            return false;
        }
        output.close();
    }

    const int descriptor = ::open(temporary.c_str(), O_RDONLY);
    if (descriptor < 0) {
        const int open_errno = errno;
        fs::remove(temporary, filesystem_error);
        error = std::string("open failed: ") +
                std::strerror(open_errno);
        return false;
    }
    const int sync_result = ::fsync(descriptor);
    const int sync_errno = errno;
    ::close(descriptor);
    if (sync_result != 0) {
        fs::remove(temporary, filesystem_error);
        error = std::string("fsync failed: ") +
                std::strerror(sync_errno);
        return false;
    }

    fs::rename(temporary, path, filesystem_error);
    if (filesystem_error) {
        fs::remove(temporary, filesystem_error);
        error = "atomic rename failed: " +
                filesystem_error.message();
        return false;
    }

    if (!parent.empty()) {
        const int directory =
            ::open(parent.c_str(), O_RDONLY | O_DIRECTORY);
        if (directory < 0) {
            const int directory_errno = errno;
            error = std::string("cannot open parent directory: ") +
                    std::strerror(directory_errno);
            return false;
        }
        const int directory_sync = ::fsync(directory);
        const int directory_errno = errno;
        ::close(directory);
        if (directory_sync != 0) {
            error = std::string("directory fsync failed: ") +
                    std::strerror(directory_errno);
            return false;
        }
    }
    return true;
}

void write_json_object(const fs::path& path, const json& value) {
    std::string error;
    if (!write_json_atomic(path, value, error)) {
        std::cerr << "Cannot write " << path.string()
                  << ": " << error << '\n';
    }
}

fs::path run_state_path(const Arguments& args) {
    return fs::path(args.plan).parent_path() / "run-state.json";
}

fs::path transaction_state_path(const Arguments& args) {
    return fs::path(args.plan).parent_path() / "transaction.json";
}

bool persist_transaction(
    const Arguments& args,
    json& transaction,
    std::string& error
) {
    transaction["updatedAtUnix"] = unix_now();
    return write_json_atomic(
        transaction_state_path(args), transaction, error);
}

json record_action_outcome(const Arguments& args, bool success) {
    json state = read_json_object(run_state_path(args));
    std::ifstream plan_input(args.plan, std::ios::binary);
    if (!plan_input) {
        return state;
    }

    json plan;
    plan_input >> plan;
    if (!plan.contains("actions") || !plan["actions"].is_array()) {
        return state;
    }

    const long long now = unix_now();
    constexpr long long kWindowSeconds = 300;
    constexpr int kThreshold = 3;

    if (!state.contains("actionHistory") ||
        !state["actionHistory"].is_object()) {
        state["actionHistory"] = json::object();
    }

    for (const json& action : plan["actions"]) {
        const std::string status =
            action.value("status", std::string{});
        if (status != "approved" && status != "ready_for_auto") {
            continue;
        }
        const std::string signature = action_signature(action);
        if (signature.empty()) {
            continue;
        }

        json history =
            state["actionHistory"].value(signature, json::object());
        int consecutive =
            history.value("consecutiveFailures", 0);
        json failures = json::array();
        if (history.contains("failureTimestamps") &&
            history["failureTimestamps"].is_array()) {
            for (const json& timestamp : history["failureTimestamps"]) {
                if (timestamp.is_number_integer() &&
                    timestamp.get<long long>() >=
                        now - kWindowSeconds) {
                    failures.push_back(timestamp);
                }
            }
        }

        if (success) {
            consecutive = 0;
            history["circuitBroken"] = false;
            history["successCount"] =
                history.value("successCount", 0) + 1;
        } else {
            ++consecutive;
            failures.push_back(now);
            history["failureCount"] =
                history.value("failureCount", 0) + 1;
            history["lastFailureUnix"] = now;
            if (consecutive >= kThreshold &&
                failures.size() >= kThreshold) {
                history["circuitBroken"] = true;
            }
        }

        history["consecutiveFailures"] = consecutive;
        history["failureTimestamps"] = failures;
        history["lastOutcome"] = success ? "success" : "failure";
        history["updatedAtUnix"] = now;
        state["actionHistory"][signature] = history;
    }

    json broken = json::array();
    for (auto it = state["actionHistory"].begin();
         it != state["actionHistory"].end(); ++it) {
        if (it.value().value("circuitBroken", false)) {
            broken.push_back(it.key());
        }
    }
    state["circuitBreakerTripped"] = broken;
    state["circuitBreaker"] = {
        {"failureWindowSeconds", kWindowSeconds},
        {"failureThreshold", kThreshold},
    };
    state["status"] =
        broken.empty() ? "action_history_updated" : "circuit_breaker";
    write_json_object(run_state_path(args), state);
    return state;
}

json tripped_action_signatures(const Arguments& args) {
    json state = read_json_object(run_state_path(args));
    json tripped = json::array();
    if (!state.contains("actionHistory") ||
        !state["actionHistory"].is_object()) {
        return tripped;
    }

    std::ifstream plan_input(args.plan, std::ios::binary);
    if (!plan_input) {
        return tripped;
    }
    json plan;
    plan_input >> plan;
    if (!plan.contains("actions") || !plan["actions"].is_array()) {
        return tripped;
    }

    const long long now = unix_now();
    bool changed = false;
    for (const json& action : plan["actions"]) {
        const std::string status =
            action.value("status", std::string{});
        if (status != "approved" && status != "ready_for_auto") {
            continue;
        }
        const std::string signature = action_signature(action);
        if (!state["actionHistory"].contains(signature)) {
            continue;
        }
        json& history = state["actionHistory"][signature];
        const long long last_failure =
            history.value("lastFailureUnix", 0LL);
        const bool active =
            history.value("circuitBroken", false) &&
            last_failure >= now - 300;
        history["circuitBroken"] = active;
        if (active) {
            tripped.push_back(signature);
            changed = true;
        }
    }
    if (changed) {
        write_json_object(run_state_path(args), state);
    }
    return tripped;
}

void close_eda_for_recovery(const Arguments& args) {
    if (!args.session.empty()) {
        run_command(
            fs::path(args.cli),
            {"session", "close", "--session", args.session,
             "--destroy"},
            true, false);
    }
    if (!args.keep_server) {
        run_command(fs::path(args.cli), {"stop"}, true, false);
        std::this_thread::sleep_for(std::chrono::seconds(5));
    } else {
        std::this_thread::sleep_for(std::chrono::seconds(1));
    }
}

int recover(const Arguments& args, const json& failure) {
    std::cerr << "Verification failed; starting recovery\n";
    record_action_outcome(args, false);
    if (!failure.is_null()) {
        std::cerr << failure.dump(2) << '\n';
    }

    close_eda_for_recovery(args);

    const ProcessResult rollback_baseline =
        run_tool("snapshot",
                 {"compare", "--project", args.project_path,
                  "--root", args.snapshot_root},
                 false);
    if (rollback_baseline.exit_code != 0 ||
        !rollback_baseline.value.is_object() ||
        !rollback_baseline.value.value("ok", false)) {
        std::cerr << rollback_baseline.raw << '\n';
        return fail(
            "Cannot determine current project fingerprint before rollback");
    }
    const std::string rollback_fingerprint =
        rollback_baseline.value.value(
            "projectFingerprint", std::string{});
    if (rollback_fingerprint.empty()) {
        return fail(
            "Snapshot compare did not return a project fingerprint");
    }

    json transaction =
        read_json_object(transaction_state_path(args));
    if (transaction.empty()) {
        transaction = {
            {"format", "EDA_AI_Fixer safe-run transaction v1"},
            {"projectPath", fs::absolute(args.project_path).string()},
            {"snapshotRoot", fs::absolute(args.snapshot_root).string()},
            {"rescue", fs::absolute(args.rescue).string()},
            {"plan", fs::absolute(args.plan).string()},
            {"preApplyFingerprint",
             rollback_baseline.value.value(
                 "snapshotFingerprint", std::string{})},
            {"startedAtUnix", unix_now()},
        };
    }

    const std::string recorded_rollback =
        transaction.value(
            "rollbackFingerprint", std::string{});
    const std::string post_apply =
        transaction.value(
            "postApplyFingerprint", std::string{});
    const std::string expected_fingerprint =
        !recorded_rollback.empty() ? recorded_rollback : post_apply;
    if (!expected_fingerprint.empty() &&
        rollback_fingerprint != expected_fingerprint) {
        transaction["status"] = "conflict";
        transaction["observedFingerprint"] = rollback_fingerprint;
        transaction["expectedRollbackFingerprint"] =
            expected_fingerprint;
        transaction["conflictReason"] =
            "project fingerprint changed after apply; rollback refused";
        transaction["finishedAtUnix"] = unix_now();
        std::string persist_error;
        persist_transaction(args, transaction, persist_error);
        return fail(
            "Project changed after apply; automatic rollback refused");
    }

    transaction["status"] = "rolling_back";
    transaction["lastFailure"] = failure;
    transaction["rollbackFingerprint"] = rollback_fingerprint;
    transaction["rollbackStartedAtUnix"] = unix_now();
    std::string transaction_error;
    const bool rollback_state_persisted =
        persist_transaction(args, transaction, transaction_error);
    if (!rollback_state_persisted) {
        std::cerr << "Warning: cannot persist rollback state: "
                  << transaction_error << '\n';
    }

    ProcessResult restore;
    std::vector<std::string> restore_arguments = {
        "restore",
        "--project",
        args.project_path,
        "--root",
        args.snapshot_root,
        "--rescue",
        args.rescue,
        "--expect-fingerprint",
        rollback_fingerprint,
        "--apply",
    };
    if (args.keep_server) {
        restore_arguments.push_back("--in-place");
    }
    for (int attempt = 0; attempt < 6; ++attempt) {
        restore = run_tool("snapshot", restore_arguments, false);
        if (restore.exit_code == 0) {
            break;
        }
        std::this_thread::sleep_for(std::chrono::seconds(3));
    }
    if (restore.exit_code != 0) {
        transaction["status"] = "rollback_failed";
        transaction["rollbackError"] = restore.raw;
        transaction["finishedAtUnix"] = unix_now();
        persist_transaction(args, transaction, transaction_error);
        std::cerr << restore.raw << '\n';
        return fail("Automatic snapshot restore failed");
    }

    const auto compare =
        run_tool("snapshot", {"compare", "--project", args.project_path,
                              "--root", args.snapshot_root},
                 false);
    if (compare.exit_code != 0 || !compare.value.is_object() ||
        !compare.value.value("identical", false)) {
        transaction["status"] = "rollback_unverified";
        transaction["finishedAtUnix"] = unix_now();
        persist_transaction(args, transaction, transaction_error);
        std::cerr << compare.raw << '\n';
        return fail("Recovery completed but verification failed");
    }

    transaction["status"] = "rolled_back";
    transaction["recoveryVerified"] = true;
    transaction["rolledBackAtUnix"] = unix_now();
    transaction["finishedAtUnix"] = unix_now();
    transaction["postRollbackFingerprint"] =
        compare.value.value("projectFingerprint", std::string{});
    const bool final_rollback_state_persisted =
        persist_transaction(args, transaction, transaction_error);
    if (!final_rollback_state_persisted) {
        std::cerr << "Warning: cannot persist rolled-back state: "
                  << transaction_error << '\n';
    }

    const json rollback_record = {
        {"status", "rolled_back"},
        {"recoveryVerified", true},
        {"rolledBackAtUnix", unix_now()},
        {"expectedRollbackFingerprint", rollback_fingerprint},
        {"restoredFingerprint",
         compare.value.value("projectFingerprint", std::string{})},
        {"transactionJournalUpdated",
         final_rollback_state_persisted},
        {"failure", failure},
        {"restore", restore.value},
        {"compare", compare.value},
    };
    const fs::path rollback_path =
        fs::path(args.plan).parent_path() / "rollback.json";
    write_json_object(rollback_path, rollback_record);

    json state = read_json_object(run_state_path(args));
    state["status"] = "rolled_back";
    state["recoveryVerified"] = true;
    state["rolledBackAtUnix"] = unix_now();
    state["rollbackArtifact"] = "rollback.json";
    state["rollbackFailure"] = failure;
    write_json_object(run_state_path(args), state);

    std::cout << json({
                     {"ok", false},
                     {"status", "rolled_back"},
                     {"recoveryVerified", true},
                     {"rollbackArtifact", "rollback.json"},
                     {"failure", failure},
                     {"restore", restore.value},
                     {"compare", compare.value},
                 }).dump(2)
              << '\n';
    return 1;
}

int recover_persisted_transaction(const std::string& journal_argument) {
    const fs::path journal_path = fs::absolute(journal_argument);
    json transaction = read_json_object(journal_path);
    if (transaction.empty()) {
        return fail(
            "Transaction journal is missing or invalid: " +
            journal_path.string());
    }
    if (transaction.value("format", std::string{}) !=
        "EDA_AI_Fixer safe-run transaction v1") {
        return fail("Unsupported transaction journal format");
    }

    Arguments args;
    args.project_path =
        transaction.value("projectPath", std::string{});
    args.snapshot_root =
        transaction.value("snapshotRoot", std::string{});
    args.rescue = transaction.value("rescue", std::string{});
    args.plan = transaction.value("plan", std::string{});
    args.session = transaction.value("session", std::string{});
    args.cli = transaction.value(
        "cli", eda_fixer::default_eda_cli());
    args.keep_server =
        transaction.value("keepServer", false);
    if (args.project_path.empty() || args.snapshot_root.empty() ||
        args.rescue.empty() || args.plan.empty()) {
        return fail(
            "Transaction journal is missing required paths");
    }

    std::error_code path_error;
    const fs::path expected_journal = fs::weakly_canonical(
        transaction_state_path(args), path_error);
    if (path_error) {
        return fail("Cannot resolve transaction journal path");
    }
    const fs::path actual_journal = fs::weakly_canonical(
        journal_path, path_error);
    if (path_error || expected_journal != actual_journal) {
        return fail(
            "Transaction journal path does not match its plan directory");
    }

    std::optional<eda_fixer::ProjectLock> project_lock;
    if (!eda_fixer::project_lock_held_by_ancestor()) {
        project_lock.emplace(
            args.project_path,
            eda_fixer::default_project_lock_root(),
            "exclusive",
            "safe_run:recover",
            0.0);
        try {
            project_lock->acquire();
        } catch (const std::exception& error) {
            return fail(error.what());
        }
        ::setenv("EDA_FIXER_PROJECT_LOCK_HELD", "1", 1);
    }

    transaction = read_json_object(journal_path);
    const std::string status =
        transaction.value("status", std::string{});
    const std::string artifact = journal_path.filename().string();

    if (status == "verified" || status == "rolled_back" ||
        status == "aborted") {
        std::cout << json({
                         {"ok", true},
                         {"status", "already_terminal"},
                         {"transactionStatus", status},
                         {"transactionArtifact", artifact},
                     }).dump(2)
                  << '\n';
        return 0;
    }
    if (status == "conflict" ||
        status == "rollback_failed" ||
        status == "rollback_unverified") {
        std::cout << json({
                         {"ok", false},
                         {"status", "manual_review_required"},
                         {"transactionStatus", status},
                         {"transactionArtifact", artifact},
                     }).dump(2)
                  << '\n';
        return 1;
    }
    if (status != "applying" && status != "verifying" &&
        status != "rolling_back") {
        return fail("Unsupported transaction status: " + status);
    }

    close_eda_for_recovery(args);
    const ProcessResult current =
        run_tool("snapshot",
                 {"compare", "--project", args.project_path,
                  "--root", args.snapshot_root},
                 false);
    const std::string observed =
        current.exit_code == 0 && current.value.is_object()
            ? current.value.value(
                  "projectFingerprint", std::string{})
            : std::string{};
    const std::string pre_apply =
        transaction.value(
            "preApplyFingerprint", std::string{});
    const std::string rollback_fingerprint =
        transaction.value(
            "rollbackFingerprint", std::string{});

    if (observed.empty()) {
        transaction["status"] = "conflict";
        transaction["observedFingerprint"] = std::string{};
        transaction["conflictReason"] =
            "cannot determine current project fingerprint";
        transaction["finishedAtUnix"] = unix_now();
        std::string persist_error;
        persist_transaction(args, transaction, persist_error);

        std::cout << json({
                         {"ok", false},
                         {"status", "conflict"},
                         {"transactionStatus", "conflict"},
                         {"reason", transaction["conflictReason"]},
                         {"transactionArtifact", artifact},
                     }).dump(2)
                  << '\n';
        return 1;
    }

    if (status == "rolling_back" &&
        !pre_apply.empty() && observed == pre_apply) {
        transaction["status"] = "rolled_back";
        transaction["recoveryVerified"] = true;
        transaction["recoveredAtUnix"] = unix_now();
        transaction["finishedAtUnix"] = unix_now();
        transaction["postRollbackFingerprint"] = observed;
        transaction["recoverySource"] =
            "cold_start_already_restored";
        std::string persist_error;
        if (!persist_transaction(
                args, transaction, persist_error)) {
            return fail(
                "Recovery verified but transaction journal "
                "could not be updated: " + persist_error);
        }
        json run_state = read_json_object(run_state_path(args));
        run_state["status"] = "rolled_back";
        run_state["recoveryVerified"] = true;
        run_state["rollbackArtifact"] = "rollback.json";
        write_json_object(run_state_path(args), run_state);

        std::cout << json({
                         {"ok", true},
                         {"status", "rolled_back"},
                         {"recoveryVerified", true},
                         {"recoverySource",
                          "cold_start_already_restored"},
                         {"transactionArtifact", artifact},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    if ((status == "applying" || status == "verifying") &&
        !pre_apply.empty() && observed == pre_apply) {
        transaction["status"] = "aborted";
        transaction["recoveryVerified"] = true;
        transaction["finishedAtUnix"] = unix_now();
        transaction["observedFingerprint"] = observed;
        transaction["abortReason"] =
            "project still matches pre-apply fingerprint";
        std::string persist_error;
        if (!persist_transaction(
                args, transaction, persist_error)) {
            return fail(
                "Recovery verified but transaction journal "
                "could not be updated: " + persist_error);
        }
        json run_state = read_json_object(run_state_path(args));
        run_state["status"] = "aborted";
        run_state["recoveryVerified"] = true;
        write_json_object(run_state_path(args), run_state);

        std::cout << json({
                         {"ok", true},
                         {"status", "aborted"},
                         {"recoveryVerified", true},
                         {"reason", transaction["abortReason"]},
                         {"transactionArtifact", artifact},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    if (status == "rolling_back" &&
        !rollback_fingerprint.empty() &&
        observed == rollback_fingerprint) {
        json failure = transaction.value(
            "lastFailure", json::object());
        if (!failure.is_object() || failure.empty()) {
            failure = {
                {"stage", "cold_recovery"},
                {"reason", "resuming persisted rollback"},
            };
        }
        recover(args, failure);
        const json final_transaction =
            read_json_object(journal_path);
        return final_transaction.value(
                   "status", std::string{}) == "rolled_back"
                   ? 0
                   : 1;
    }

    transaction["status"] = "conflict";
    transaction["observedFingerprint"] = observed;
    transaction["expectedRollbackFingerprint"] =
        rollback_fingerprint;
    transaction["conflictReason"] =
        "project fingerprint does not match a safe recovery state";
    transaction["finishedAtUnix"] = unix_now();
    std::string persist_error;
    persist_transaction(args, transaction, persist_error);

    json run_state = read_json_object(run_state_path(args));
    run_state["status"] = "recovery_conflict";
    run_state["transactionArtifact"] = artifact;
    run_state["observedFingerprint"] = observed;
    write_json_object(run_state_path(args), run_state);

    std::cout << json({
                     {"ok", false},
                     {"status", "conflict"},
                     {"transactionStatus", "conflict"},
                     {"reason", transaction["conflictReason"]},
                     {"observedFingerprint", observed},
                     {"expectedRollbackFingerprint",
                      rollback_fingerprint},
                     {"transactionArtifact", artifact},
                 }).dump(2)
              << '\n';
    return 1;
}

}  // namespace

int main(int argc, char** argv) {
    Arguments args;

    for (int i = 1; i < argc; ++i) {
        const std::string option = argv[i];

        if (option == "--help") {
            usage();
            return 0;
        }
        if (option == "--apply") {
            args.apply = true;
            continue;
        }
        if (option == "--keep-server") {
            args.keep_server = true;
            continue;
        }

        bool parsed = true;
        if (option == "--cli") {
            parsed = read_argument(argc, argv, i, args.cli);
        } else if (option == "--session") {
            parsed = read_argument(argc, argv, i, args.session);
        } else if (option == "--project-id") {
            parsed = read_argument(argc, argv, i, args.project_id);
        } else if (option == "--schematic") {
            parsed = read_argument(argc, argv, i, args.schematic);
        } else if (option == "--page") {
            parsed = read_argument(argc, argv, i, args.page);
        } else if (option == "--plan") {
            parsed = read_argument(argc, argv, i, args.plan);
        } else if (option == "--project-path") {
            parsed = read_argument(argc, argv, i, args.project_path);
        } else if (option == "--snapshot-root") {
            parsed = read_argument(argc, argv, i, args.snapshot_root);
        } else if (option == "--rescue") {
            parsed = read_argument(argc, argv, i, args.rescue);
        } else if (option == "--recover-transaction") {
            parsed = read_argument(
                argc, argv, i, args.recover_transaction);
        } else {
            return fail("Unknown option: " + option);
        }

        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }
    std::signal(SIGINT, handle_interruption);
    std::signal(SIGTERM, handle_interruption);
    std::signal(SIGPIPE, SIG_IGN);

    if (!args.recover_transaction.empty()) {
        return recover_persisted_transaction(
            args.recover_transaction);
    }

    if (args.session.empty() || args.project_id.empty() ||
        args.schematic.empty() || args.page.empty() ||
        args.plan.empty() || args.project_path.empty() ||
        args.snapshot_root.empty() || args.rescue.empty()) {
        usage();
        return 2;
    }
    std::error_code project_error;
    const fs::path project_path_object =
        fs::absolute(args.project_path);
    const bool archive_project =
        fs::is_regular_file(project_path_object, project_error) &&
        project_path_object.extension() == ".epro2";
    if (!archive_project &&
        fs::is_regular_file(project_path_object, project_error)) {
        args.project_path = project_path_object.parent_path().string();
    }
    const bool valid_project_path =
        archive_project ||
        fs::is_directory(args.project_path);
    if (!valid_project_path ||
        !fs::is_directory(args.snapshot_root)) {
        return fail("Project or snapshot directory is missing");
    }
    if (fs::exists(args.rescue)) {
        return fail("Rescue directory already exists");
    }

    std::optional<eda_fixer::ProjectLock> project_lock;
    if (!eda_fixer::project_lock_held_by_ancestor()) {
        project_lock.emplace(
            args.project_path,
            eda_fixer::default_project_lock_root(),
            "exclusive",
            "safe_run",
            0.0);
        try {
            project_lock->acquire();
        } catch (const std::exception& error) {
            return fail(error.what());
        }
        ::setenv("EDA_FIXER_PROJECT_LOCK_HELD", "1", 1);
    }

    std::ifstream plan_input(args.plan, std::ios::binary);
    json plan_document;
    plan_input >> plan_document;
    if (!plan_document.value("ok", false) ||
        !plan_document.contains("actions") ||
        !plan_document["actions"].is_array()) {
        return fail("Approved plan is invalid");
    }

    json approved_targets = json::array();
    for (const json& action : plan_document["actions"]) {
        const std::string status =
            action.value("status", std::string{});
        if (status == "approved" || status == "ready_for_auto") {
            approved_targets.push_back(action);
        }
    }
    if (approved_targets.empty()) {
        return fail("Approved plan has no executable actions");
    }
    const json tripped = tripped_action_signatures(args);
    if (!tripped.empty()) {
        json state = read_json_object(run_state_path(args));
        state["status"] = "circuit_breaker";
        state["circuitBreakerTripped"] = tripped;
        state["circuitBreakerMessage"] =
            "Repeated identical repair failures; manual review required.";
        write_json_object(run_state_path(args), state);

        std::cout << json({
                         {"ok", false},
                         {"status", "circuit_breaker"},
                         {"circuitBreakerTripped", tripped},
                         {"failureWindowSeconds", 300},
                         {"failureThreshold", 3},
                         {"message",
                          "AI repair was paused after repeated identical "
                          "failures. Transfer to manual review."},
                     }).dump(2)
                  << '\n';
        return 1;
    }


    const auto baseline =
        run_tool("snapshot", {"compare", "--project", args.project_path,
                              "--root", args.snapshot_root});
    if (interruption_requested()) {
        return fail("Interrupted before applying plan");
    }
    if (baseline.exit_code != 0 || !baseline.value.is_object() ||
        !baseline.value.value("identical", false)) {
        std::cerr << baseline.raw << '\n';
        return fail("Project does not match its pre-repair snapshot");
    }

    std::vector<std::string> apply_arguments = {
        "--plan",       args.plan,       "--session",
        args.session,   "--project-id",  args.project_id,
        "--schematic",  args.schematic,  "--page",
        args.page,      "--project-path", args.project_path,
        "--snapshot-root", args.snapshot_root,
        "--cli",        args.cli,
    };
    if (args.apply) {
        apply_arguments.push_back("--apply");
    }

    if (!args.apply) {
        std::cout << json({
                         {"ok", true},
                         {"dryRun", true},
                         {"steps",
                          {
                              "verify baseline snapshot",
                              "execute approved plan",
                              "compare native DRC counts",
                              "restore snapshot on failure",
                          }},
                         {"applyArguments", apply_arguments},
                     }).dump(2)
                  << '\n';
        return 0;
    }
    if (interruption_requested()) {
        return fail("Interrupted before applying plan");
    }

    const std::string baseline_fingerprint =
        baseline.value.value("projectFingerprint", std::string{});
    if (baseline_fingerprint.empty()) {
        return fail(
            "Baseline snapshot comparison is missing a project fingerprint");
    }
    if (fs::exists(transaction_state_path(args))) {
        return fail(
            "Run already has a transaction journal; use a new run directory");
    }

    json transaction = {
        {"format", "EDA_AI_Fixer safe-run transaction v1"},
        {"status", "applying"},
        {"projectPath", fs::absolute(args.project_path).string()},
        {"snapshotRoot", fs::absolute(args.snapshot_root).string()},
        {"rescue", fs::absolute(args.rescue).string()},
        {"plan", fs::absolute(args.plan).string()},
        {"session", args.session},
        {"cli", args.cli},
        {"keepServer", args.keep_server},
        {"preApplyFingerprint", baseline_fingerprint},
        {"snapshotFingerprint",
         baseline.value.value("snapshotFingerprint", std::string{})},
        {"startedAtUnix", unix_now()},
    };
    std::string transaction_error;
    if (!persist_transaction(args, transaction, transaction_error)) {
        return fail(
            "Cannot persist transaction journal: " + transaction_error);
    }

    const auto applied = run_tool("apply_plan", apply_arguments);
    if (interruption_requested()) {
        json failure = {
            {"stage", "interrupted"},
            {"signal", static_cast<int>(g_interruption_signal)},
            {"reason", "termination signal received"},
        };
        if (applied.value.is_object()) {
            failure["result"] = applied.value;
        }
        return recover(args, failure);
    }
    if (applied.exit_code != 0 || !applied.value.is_object()) {
        std::cerr << applied.raw << '\n';
        json failure = {
            {"stage", "apply_plan"},
            {"exitCode", applied.exit_code},
            {"raw", applied.raw},
        };
        if (applied.value.is_object()) {
            failure["result"] = applied.value;
        }
        return recover(args, failure);
    }

    transaction["status"] = "verifying";
    transaction["applyExitCode"] = applied.exit_code;
    transaction["verificationStartedAtUnix"] = unix_now();
    if (!persist_transaction(args, transaction, transaction_error)) {
        return recover(
            args,
            {
                {"stage", "transaction_journal"},
                {"reason",
                 "cannot persist verification state: " +
                     transaction_error},
                {"result", applied.value},
            });
    }

    close_eda_for_recovery(args);

    ProcessResult difference;
    for (int attempt = 0; attempt < 10; ++attempt) {
        difference =
            run_tool("snapshot", {"compare", "--project", args.project_path,
                                  "--root", args.snapshot_root});
        if (interruption_requested()) {
            break;
        }
        if (difference.exit_code == 0 &&
            difference.value.is_object() &&
            !difference.value.value("identical", true)) {
            break;
        }
        std::this_thread::sleep_for(std::chrono::seconds(1));
    }

    if (interruption_requested()) {
        return recover(
            args,
            {
                {"stage", "interrupted"},
                {"signal", static_cast<int>(g_interruption_signal)},
                {"reason", "termination signal received"},
                {"result", applied.value},
            });
    }
    if (difference.exit_code != 0 || !difference.value.is_object()) {
        std::cerr << difference.raw << '\n';
        return recover(
            args,
            {
                {"stage", "snapshot_compare"},
                {"exitCode", difference.exit_code},
                {"raw", difference.raw},
                {"result", applied.value},
            });
    }
    if (difference.value.value("identical", true)) {
        std::cerr << "No persisted project change was detected\n";
        return recover(
            args,
            {
                {"stage", "no_persisted_change"},
                {"compare", difference.value},
                {"result", applied.value},
            });
    }

    const std::string post_apply_fingerprint =
        difference.value.value("projectFingerprint", std::string{});
    if (post_apply_fingerprint.empty()) {
        return recover(
            args,
            {
                {"stage", "project_fingerprint"},
                {"reason",
                 "post-apply project fingerprint is missing"},
                {"result", applied.value},
            });
    }

    transaction["postApplyFingerprint"] = post_apply_fingerprint;
    transaction["postApplyCapturedAtUnix"] = unix_now();
    if (!persist_transaction(args, transaction, transaction_error)) {
        return recover(
            args,
            {
                {"stage", "transaction_journal"},
                {"reason",
                 "cannot persist post-apply fingerprint: " +
                     transaction_error},
                {"result", applied.value},
            });
    }

    const std::size_t before_count =
        applied.value.contains("beforeDrc") &&
                applied.value["beforeDrc"].is_array()
            ? applied.value["beforeDrc"].size()
            : static_cast<std::size_t>(-1);
    const std::size_t after_count = drc_count(applied.value);

    if (before_count == static_cast<std::size_t>(-1) ||
        after_count == static_cast<std::size_t>(-1)) {
        std::cerr << applied.raw << '\n';
        return recover(
            args,
            {
                {"stage", "verification_data"},
                {"reason", "beforeDrc or afterDrc is missing"},
                {"result", applied.value},
            });
    }

    const auto before_fingerprints =
        fingerprint_map(applied.value["beforeDrc"]);
    const auto after_fingerprints =
        fingerprint_map(applied.value["afterDrc"]);

    json introduced = json::array();
    json persisting = json::array();
    json resolved = json::array();
    std::set<std::string> matched_before_fingerprints;

    for (const auto& entry : after_fingerprints) {
        const auto exact_before =
            before_fingerprints.find(entry.first);
        if (exact_before != before_fingerprints.end()) {
            persisting.push_back({
                {"fingerprint", entry.first},
                {"problem", entry.second},
            });
            matched_before_fingerprints.insert(exact_before->first);
            continue;
        }

        const std::pair<const std::string, json>* reduced_from = nullptr;
        for (const auto& before_entry : before_fingerprints) {
            if (matched_before_fingerprints.count(before_entry.first) != 0) {
                continue;
            }
            if (is_group_reduction(entry.second, before_entry.second)) {
                reduced_from = &before_entry;
                break;
            }
        }
        if (reduced_from != nullptr) {
            persisting.push_back({
                {"fingerprint", entry.first},
                {"problem", entry.second},
                {"change", "group_reduced"},
                {"derivedFromFingerprint", reduced_from->first},
            });
            matched_before_fingerprints.insert(reduced_from->first);
        } else {
            introduced.push_back({
                {"fingerprint", entry.first},
                {"problem", entry.second},
            });
        }
    }
    for (const auto& entry : before_fingerprints) {
        if (after_fingerprints.find(entry.first) !=
                after_fingerprints.end() ||
            matched_before_fingerprints.count(entry.first) != 0) {
            continue;
        }
        resolved.push_back({
            {"fingerprint", entry.first},
            {"problem", entry.second},
        });
    }

    bool target_resolved = true;
    for (const json& action : approved_targets) {
        const std::string selected_action =
            action.value("selectedAction", std::string{});
        const json apply_result =
            applied.value.contains("applyResult") &&
                    applied.value["applyResult"].is_object()
                ? applied.value["applyResult"]
                : applied.value;
        if (selected_action == "set_property") {
            const std::string issue_id =
                action.value("issueId", std::string{});
            const std::string expected =
                action.value("propertyValue", std::string{});
            target_resolved =
                target_resolved &&
                apply_result.contains("propertyStates") &&
                apply_result["propertyStates"].contains(issue_id) &&
                apply_result["propertyStates"][issue_id].value(
                    "value", std::string{}) == expected;
            continue;
        }
        if (selected_action == "rename_designator") {
            continue;
        }
        if (selected_action == "set_no_connect") {
            const json pin_states =
                apply_result.value("pinStates", json::object());
            if (action.contains("primitiveIds") &&
                action["primitiveIds"].is_array()) {
                for (const json& id_value : action["primitiveIds"]) {
                    if (id_value.is_string()) {
                        target_resolved =
                            target_resolved &&
                            pin_states.value(
                                id_value.get<std::string>(), false);
                    }
                }
            }
            continue;
        }
        if (selected_action == "connect_pin") {
            const json netlist =
                apply_result.value(
                    "netlistVerification", json::object());
            target_resolved =
                target_resolved && netlist.value("ok", false);
            continue;
        }
        const std::string fingerprint =
            action.value("fingerprint", std::string{});
        if (!fingerprint.empty()) {
            target_resolved =
                target_resolved &&
                after_fingerprints.find(fingerprint) ==
                    after_fingerprints.end();
        }
        if (action.contains("primitiveIds") &&
            action["primitiveIds"].is_array()) {
            for (const json& id_value : action["primitiveIds"]) {
                if (id_value.is_string()) {
                    target_resolved =
                        target_resolved &&
                        !contains_target_primitive(
                            after_fingerprints,
                            id_value.get<std::string>());
                }
            }
        }
    }

    if (!introduced.empty() || !target_resolved) {
        std::cerr << json({
                         {"status", "regression_detected"},
                         {"introduced", introduced},
                         {"resolved", resolved},
                         {"persisting", persisting},
                         {"targetResolved", target_resolved},
                     }).dump(2)
                  << '\n';
        return recover(
            args,
            {
                {"stage", "drc_regression"},
                {"reason", "introduced DRC or unresolved target"},
                {"introduced", introduced},
                {"resolved", resolved},
                {"persisting", persisting},
                {"targetResolved", target_resolved},
                {"result", applied.value},
            });
    }

    const ProcessResult cold_context =
        run_tool("context",
                 {"--project", args.project_path,
                  "--schematic", args.schematic,
                  "--page", args.page,
                  "--new-session",
                  "--cli", args.cli,
                  "--drc"});
    const bool cold_context_ok =
        cold_context.exit_code == 0 &&
        cold_context.value.is_object() &&
        cold_context.value.value("ok", false);
    const std::string cold_session =
        cold_context_ok
            ? cold_context.value.value(
                  "sessionId", std::string{})
            : std::string{};
    bool cold_ready =
        cold_context_ok && !cold_session.empty() &&
        cold_context.value.value("drcReady", false) &&
        cold_context.value.contains("drc") &&
        cold_context.value["drc"].is_array();

    json cold_missing = json::array();
    json cold_unexpected = json::array();
    std::size_t cold_drc_count = 0;
    if (cold_ready) {
        const auto cold_fingerprints =
            fingerprint_map(cold_context.value["drc"]);
        cold_drc_count = cold_fingerprints.size();
        for (const auto& entry : after_fingerprints) {
            if (cold_fingerprints.find(entry.first) ==
                cold_fingerprints.end()) {
                cold_missing.push_back({
                    {"fingerprint", entry.first},
                    {"problem", entry.second},
                });
            }
        }
        for (const auto& entry : cold_fingerprints) {
            if (after_fingerprints.find(entry.first) ==
                after_fingerprints.end()) {
                cold_unexpected.push_back({
                    {"fingerprint", entry.first},
                    {"problem", entry.second},
                });
            }
        }
    }

    if (!cold_session.empty()) {
        Arguments cold_args = args;
        cold_args.session = cold_session;
        close_eda_for_recovery(cold_args);
    }
    if (!cold_ready) {
        std::cerr << cold_context.raw << '\n';
        return recover(
            args,
            {
                {"stage", "cold_reopen"},
                {"reason",
                 "reopened project did not produce DRC results"},
                {"exitCode", cold_context.exit_code},
                {"result", applied.value},
            });
    }
    if (!cold_missing.empty() || !cold_unexpected.empty()) {
        std::cerr << json({
                          {"status", "cold_drc_mismatch"},
                          {"missing", cold_missing},
                          {"unexpected", cold_unexpected},
                      }).dump(2)
                  << '\n';
        return recover(
            args,
            {
                {"stage", "cold_drc_mismatch"},
                {"reason",
                 "reopened project DRC differs from saved-session DRC"},
                {"missing", cold_missing},
                {"unexpected", cold_unexpected},
                {"result", applied.value},
            });
    }

    transaction["coldStartVerified"] = true;
    transaction["coldStartVerifiedAtUnix"] = unix_now();
    transaction["coldDrcCount"] = cold_drc_count;
    transaction["status"] = "verified";
    transaction["postApplyFingerprint"] = post_apply_fingerprint;
    transaction["verifiedAtUnix"] = unix_now();
    transaction["finishedAtUnix"] = unix_now();
    if (!persist_transaction(args, transaction, transaction_error)) {
        return recover(
            args,
            {
                {"stage", "transaction_journal"},
                {"reason",
                 "cannot persist verified transaction state: " +
                     transaction_error},
                {"result", applied.value},
            });
    }

    std::cout << json({
                     {"ok", true},
                     {"status", "applied_and_verified"},
                     {"transactionArtifact", "transaction.json"},
                       {"coldStartVerified", true},
                       {"coldDrcCount", cold_drc_count},
                     {"drcBefore", before_count},
                     {"drcAfter", after_count},
                     {"drcRegression",
                      {
                          {"resolved", resolved},
                          {"persisting", persisting},
                          {"introduced", introduced},
                          {"targetResolved", target_resolved},
                      }},
                     {"rescueCreated", false},
                     {"applyResult", applied.value},
                     {"difference", difference.value},
                 }).dump(2)
              << '\n';
    return 0;
}
