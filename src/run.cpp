#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <random>
#include <sstream>
#include <string>
#include <vector>

#include <sys/wait.h>

#include "eda_cli.hpp"
#include "json.hpp"
#include "process_timeout.hpp"

namespace {

namespace fs = std::filesystem;
using json = nlohmann::json;

struct Arguments {
    std::string cli = eda_fixer::default_eda_cli();
    std::string project;
    std::string schematic;
    std::string page;
    std::string runs_root = "runs";
    int max_rounds = 3;
};

struct ProcessResult {
    int exit_code = -1;
    std::string raw;
    json value;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  run --project EPRJ3 [--schematic NAME] [--page NAME] \\\n"
        << "      [--runs-root DIR] [--max-rounds 1..3] [--cli PATH]\n";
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

std::string shell_quote(const std::string& value) {
    std::string result = "'";
    for (char ch : value) {
        if (ch == '\'') {
            result += "'\\''";
        } else {
            result += ch;
        }
    }
    result += "'";
    return result;
}

fs::path executable_directory() {
    std::error_code error;
    const fs::path executable = fs::read_symlink("/proc/self/exe", error);
    return error ? fs::current_path() : executable.parent_path();
}

ProcessResult run_executable(const fs::path& executable,
                             const std::vector<std::string>& arguments,
                             int timeout_seconds = -1) {
    if (timeout_seconds < 0) {
        timeout_seconds =
            eda_fixer::subprocess_timeout_seconds();
    }
    std::ostringstream command;
    if (timeout_seconds > 0) {
        command << eda_fixer::timeout_prefix(timeout_seconds);
    }
    command << shell_quote(executable.string());
    for (const std::string& argument : arguments) {
        command << ' ' << shell_quote(argument);
    }
    command << " 2>&1";

    ProcessResult result;
    FILE* pipe = popen(command.str().c_str(), "r");
    if (pipe == nullptr) {
        result.raw = "popen failed";
        return result;
    }

    std::array<char, 4096> buffer{};
    while (std::fgets(buffer.data(), buffer.size(), pipe) != nullptr) {
        result.raw += buffer.data();
    }
    const int status = pclose(pipe);
    result.exit_code =
        WIFEXITED(status) ? WEXITSTATUS(status) : status;

    std::size_t start = result.raw.rfind("\n{");
    if (start != std::string::npos) {
        ++start;
    } else {
        start = result.raw.find('{');
    }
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
    return result;
}

ProcessResult run_tool(const std::string& name,
                       const std::vector<std::string>& arguments) {
    return run_executable(executable_directory() / name, arguments);
}

fs::path find_repo_script(const std::string& relative) {
    std::vector<fs::path> starts = {
        executable_directory(),
        fs::current_path(),
    };
    for (fs::path start : starts) {
        for (int depth = 0; depth < 8; ++depth) {
            const fs::path candidate = start / relative;
            std::error_code error;
            if (fs::is_regular_file(candidate, error)) {
                return candidate;
            }
            const fs::path parent = start.parent_path();
            if (parent == start || parent.empty()) {
                break;
            }
            start = parent;
        }
    }
    return {};
}

std::string python_executable() {
    if (const char* value = std::getenv("EDA_FIXER_PYTHON")) {
        if (*value != '\0') {
            return value;
        }
    }
    return "python3";
}

std::string new_run_id() {
    const auto now = std::chrono::system_clock::now().time_since_epoch();
    const auto millis =
        std::chrono::duration_cast<std::chrono::milliseconds>(now).count();
    std::random_device random;
    std::mt19937_64 generator(random());

    std::ostringstream output;
    output << millis << '-' << std::hex << std::setw(8)
           << std::setfill('0') << (generator() & 0xffffffffU);
    return output.str();
}

bool write_json_file(const fs::path& path, const json& value) {
    std::ofstream output(path, std::ios::binary);
    if (!output) {
        return false;
    }
    output << value.dump(2) << '\n';
    return true;
}

void append_trace(const fs::path& path, const json& entry) {
    std::ofstream output(path, std::ios::app);
    if (output) {
        output << entry.dump() << '\n';
    }
}

std::string project_directory(const std::string& project_path) {
    fs::path normalized(project_path);
    if (project_path.size() >= 3 &&
        std::isalpha(static_cast<unsigned char>(project_path[0])) &&
        project_path[1] == ':' &&
        (project_path[2] == '/' || project_path[2] == '\\')) {
        std::string rest = project_path.substr(2);
        std::replace(rest.begin(), rest.end(), '\\', '/');
        const char drive = static_cast<char>(
            std::tolower(static_cast<unsigned char>(project_path[0])));
        normalized = fs::path("/mnt/" + std::string(1, drive) + rest);
    }
    normalized = fs::absolute(normalized);
    std::error_code error;
    if (fs::is_regular_file(normalized, error)) {
        if (normalized.extension() == ".epro2") {
            return normalized.string();
        }
        return normalized.parent_path().string();
    }
    return normalized.string();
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

        bool parsed = true;
        if (option == "--cli") {
            parsed = read_argument(argc, argv, i, args.cli);
        } else if (option == "--project") {
            parsed = read_argument(argc, argv, i, args.project);
        } else if (option == "--schematic") {
            parsed = read_argument(argc, argv, i, args.schematic);
        } else if (option == "--page") {
            parsed = read_argument(argc, argv, i, args.page);
        } else if (option == "--runs-root") {
            parsed = read_argument(argc, argv, i, args.runs_root);
        } else if (option == "--max-rounds") {
            std::string value;
            parsed = read_argument(argc, argv, i, value);
            if (parsed) {
                try {
                    args.max_rounds = std::stoi(value);
                } catch (const std::exception&) {
                    return fail("--max-rounds must be an integer from 1 to 3");
                }
            }
        } else {
            return fail("Unknown option: " + option);
        }

        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    if (args.project.empty()) {
        usage();
        return 2;
    }
    if (args.max_rounds < 1 || args.max_rounds > 3) {
        return fail("--max-rounds must be an integer from 1 to 3");
    }

    const std::string run_id = new_run_id();
    const fs::path run_dir = fs::path(args.runs_root) / run_id;
    std::error_code directory_error;
    fs::create_directories(run_dir, directory_error);
    if (directory_error) {
        return fail("Cannot create run directory: " +
                    directory_error.message());
    }
    const fs::path trace_path = run_dir / "trace.jsonl";

    std::vector<std::string> context_arguments = {
        "--project", args.project, "--cli", args.cli,
    };
    if (!args.schematic.empty()) {
        context_arguments.push_back("--schematic");
        context_arguments.push_back(args.schematic);
    }
    if (!args.page.empty()) {
        context_arguments.push_back("--page");
        context_arguments.push_back(args.page);
    }

    const auto context_start = std::chrono::steady_clock::now();
    const ProcessResult context =
        run_tool("context", context_arguments);
    const auto context_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                                std::chrono::steady_clock::now() -
                                context_start)
                                .count();
    if (context.exit_code != 0 || !context.value.is_object() ||
        !context.value.value("ok", false)) {
        std::cerr << context.raw << '\n';
        append_trace(trace_path,
                     {{"step", "context"},
                      {"ok", false},
                      {"durationMs", context_ms}});
        return fail("Context resolution failed");
    }

    if (!write_json_file(run_dir / "context.json", context.value)) {
        return fail("Cannot write context artifact");
    }
    append_trace(trace_path,
                 {{"step", "context"},
                  {"ok", true},
                  {"durationMs", context_ms},
                  {"artifact", "context.json"}});

    const std::string session_id =
        context.value.value("sessionId", std::string{});
    const std::string project_id =
        context.value.value("projectId", std::string{});
    const std::string schematic =
        context.value.value("schematicName", std::string{});
    const std::string page =
        context.value.value("pageName", std::string{});

    const fs::path detect_all_script =
        find_repo_script("scripts/detect_all.py");
    if (detect_all_script.empty()) {
        return fail(
            "Cannot locate scripts/detect_all.py for multi-PCB detection");
    }
    const std::vector<std::string> document_arguments = {
        "--project", args.project,
        "--detect-bin", (executable_directory() / "detect").string(),
        "--context-bin", (executable_directory() / "context").string(),
        "--session", session_id, "--project-id", project_id,
        "--schematic-name", schematic, "--page-name", page,
        "--cli", args.cli,
    };

    const auto detect_start = std::chrono::steady_clock::now();
    std::vector<std::string> detect_arguments;
    detect_arguments.reserve(document_arguments.size() + 1);
    detect_arguments.push_back(detect_all_script.string());
    detect_arguments.insert(
        detect_arguments.end(),
        document_arguments.begin(),
        document_arguments.end());
    const ProcessResult detect = run_executable(
        fs::path(python_executable()),
        detect_arguments);
    const auto detect_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                               std::chrono::steady_clock::now() - detect_start)
                               .count();
    if (detect.exit_code != 0 || !detect.value.is_object() ||
        !detect.value.value("ok", false)) {
        std::cerr << detect.raw << '\n';
        append_trace(trace_path,
                     {{"step", "detect"},
                      {"ok", false},
                      {"durationMs", detect_ms}});
        return fail("Detection failed");
    }

    if (!write_json_file(run_dir / "round-1-detect.json", detect.value)) {
        return fail("Cannot write detection artifact");
    }
    append_trace(trace_path,
                 {{"step", "detect"},
                  {"ok", true},
                  {"durationMs", detect_ms},
                  {"artifact", "round-1-detect.json"}});

    const fs::path snapshot_dir = fs::absolute(run_dir / "snapshot");
    const auto snapshot_start = std::chrono::steady_clock::now();
    const ProcessResult snapshot = run_tool(
        "snapshot",
        {"create", "--project", project_directory(args.project), "--target",
         snapshot_dir.string()});
    const auto snapshot_ms =
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - snapshot_start)
            .count();
    if (snapshot.exit_code != 0 || !snapshot.value.is_object() ||
        !snapshot.value.value("ok", false)) {
        std::cerr << snapshot.raw << '\n';
        append_trace(trace_path,
                     {{"step", "snapshot"},
                      {"ok", false},
                      {"durationMs", snapshot_ms}});
        return fail("Snapshot creation failed");
    }
    append_trace(trace_path,
                 {{"step", "snapshot"},
                  {"ok", true},
                  {"durationMs", snapshot_ms},
                  {"artifact", snapshot_dir.string()}});

    const auto plan_start = std::chrono::steady_clock::now();
    const ProcessResult plan = run_tool(
        "plan", {"--input", (run_dir / "round-1-detect.json").string()});
    const auto plan_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                             std::chrono::steady_clock::now() - plan_start)
                             .count();
    if (plan.exit_code != 0 || !plan.value.is_object() ||
        !plan.value.value("ok", false)) {
        std::cerr << plan.raw << '\n';
        append_trace(trace_path,
                     {{"step", "plan"},
                      {"ok", false},
                      {"durationMs", plan_ms}});
        return fail("Planning failed");
    }

    if (!write_json_file(run_dir / "round-1-plan.json", plan.value)) {
        return fail("Cannot write plan artifact");
    }
    append_trace(trace_path,
                 {{"step", "plan"},
                  {"ok", true},
                  {"durationMs", plan_ms},
                  {"artifact", "round-1-plan.json"}});

    json pending_approvals = json::array();
    std::size_t auto_actions = 0;
    std::size_t suggestion_actions = 0;
    std::size_t blocked_actions = 0;
    for (const json& action : plan.value["actions"]) {
        const std::string status =
            action.value("status", std::string{});
        if (status == "ready_for_auto") {
            ++auto_actions;
        } else if (status == "awaiting_approval") {
            pending_approvals.push_back({
                {"issueId", action.value("issueId", std::string{})},
                {"code", action.value("code", std::string{})},
                {"designator",
                 action.value("designator", std::string{})},
                {"message",
                 action.value("message", std::string{})},
                {"rule", action.value("rule", std::string{})},
                {"net", action.value("net", std::string{})},
                {"uniqueId",
                 action.value("uniqueId", std::string{})},
                {"source",
                 action.value("source", std::string{})},
                {"confidence",
                 action.value("confidence", std::string{})},
                {"evidence",
                 action.value("evidence", json::object())},
                {"objects",
                 action.value("objects", json::array())},
                {"recommendation",
                 action.value("recommendation", std::string{})},
                {"primitiveIds",
                 action.value("primitiveIds", json::array())},
                {"fingerprint",
                 action.value("fingerprint", std::string{})},
                {"baseFingerprint",
                 action.value(
                     "baseFingerprint", std::string{})},
                {"pcbIndex",
                 action.contains("pcbIndex")
                     ? action["pcbIndex"]
                     : json(nullptr)},
                {"pcbName",
                 action.value("pcbName", std::string{})},
                {"pcbUuid",
                 action.value("pcbUuid", std::string{})},
                {"pcbScope",
                 action.value("pcbScope", std::string{})},
                {"allowedActions",
                 action.value("allowedActions", json::array())},
                {"availableNets",
                 action.value("availableNets", json::array())},
                {"coordinationGroupId",
                 action.contains("coordinationGroupId")
                     ? action["coordinationGroupId"]
                     : json(nullptr)},
                {"coordinationIssueIds",
                 action.value("coordinationIssueIds", json::array())},
                {"coordinationReason",
                 action.contains("coordinationReason")
                     ? action["coordinationReason"]
                     : json(nullptr)},
            });
        } else if (status == "suggestion_only") {
            ++suggestion_actions;
        } else if (status == "blocked") {
            ++blocked_actions;
        }
    }

    const std::string run_status =
        !pending_approvals.empty()
            ? "awaiting_approval"
            : (auto_actions > 0 ? "ready_for_auto" : "no_action");
    const json run_state = {
        {"ok", true},
        {"runId", run_id},
        {"status", run_status},
        {"round", 1},
        {"maxRounds", args.max_rounds},
        {"projectPath", args.project},
        {"projectRoot", project_directory(args.project)},
        {"sessionId", context.value.value("sessionId", std::string{})},
        {"projectId", context.value.value("projectId", std::string{})},
        {"schematicName",
         context.value.value("schematicName", std::string{})},
        {"pageName", context.value.value("pageName", std::string{})},
        {"pageUuid", context.value.value("pageUuid", std::string{})},
        {"snapshotRoot", snapshot_dir.string()},
        {"detectArtifact", "round-1-detect.json"},
        {"planArtifact", "round-1-plan.json"},
        {"pendingApprovals", pending_approvals},
        {"counts",
         {
             {"autoActions", auto_actions},
             {"pendingApprovals", pending_approvals.size()},
             {"suggestions", suggestion_actions},
             {"blocked", blocked_actions},
         }},
    };
    if (!write_json_file(run_dir / "run-state.json", run_state)) {
        return fail("Cannot write run state");
    }
    append_trace(trace_path,
                 {{"step", "state"},
                  {"ok", true},
                  {"status", run_status},
                  {"artifact", "run-state.json"}});

    std::cout << json({
                     {"ok", true},
                     {"mode", "run-state"},
                     {"status", run_status},
                     {"round", 1},
                     {"maxRounds", args.max_rounds},
                     {"runId", run_id},
                     {"runDirectory", fs::absolute(run_dir).string()},
                     {"sessionId", session_id},
                     {"projectId", project_id},
                     {"schematicName", schematic},
                     {"pageName", page},
                     {"detectSummary", detect.value.value(
                                           "summary", json::object())},
                     {"planSummary", plan.value.value(
                                         "summary", json::object())},
                     {"pendingApprovals", pending_approvals},
                     {"sessionLeftOpen", true},
                     {"artifacts",
                      {
                          {"context", "context.json"},
                          {"detect", "round-1-detect.json"},
                          {"plan", "round-1-plan.json"},
                          {"snapshot", snapshot_dir.string()},
                          {"state", "run-state.json"},
                          {"trace", "trace.jsonl"},
                      }},
                 }).dump(2)
              << '\n';
    return 0;
}
