#include <array>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

#include <sys/wait.h>

#include "json.hpp"

namespace {

namespace fs = std::filesystem;
using json = nlohmann::json;

struct Arguments {
    std::string cli =
        "/mnt/d/Users/23012/AppData/Local/Programs/lceda-pro/lceda-pro.exe";
    std::string runs_root = "runs";
    std::string run_id;
    std::string run_dir;
    std::string issue_id;
    std::string action;
    std::string note;
    bool apply = false;
};

struct ProcessResult {
    int exit_code = -1;
    std::string raw;
    json value;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  resume --run-id ID [--runs-root DIR] \\\n"
        << "         [--issue-id ID --action ACTION] [--note TEXT] \\\n"
        << "         [--apply] [--cli PATH]\n"
        << "  resume --run-dir DIR [same options]\n";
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

ProcessResult run_tool(const std::string& name,
                       const std::vector<std::string>& arguments) {
    const fs::path executable = executable_directory() / name;
    std::ostringstream command;
    command << "timeout 120s " << shell_quote(executable.string());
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
    return result;
}

bool write_json(const fs::path& path, const json& value) {
    std::ofstream output(path, std::ios::binary);
    if (!output) {
        return false;
    }
    output << value.dump(2) << '\n';
    return true;
}

void append_trace(const fs::path& path, const json& value) {
    std::ofstream output(path, std::ios::app);
    if (output) {
        output << value.dump() << '\n';
    }
}

std::string timestamp_suffix() {
    const auto now =
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch())
            .count();
    return std::to_string(now);
}

bool plan_has_executable_actions(const json& plan) {
    if (!plan.contains("actions") || !plan["actions"].is_array()) {
        return false;
    }
    for (const json& action : plan["actions"]) {
        const std::string status =
            action.value("status", std::string{});
        if (status == "approved" || status == "ready_for_auto") {
            return true;
        }
    }
    return false;
}

}  // namespace

int main(int argc, char** argv) {
    Arguments args;

    if (const char* cli = std::getenv("EDA_CLI")) {
        args.cli = cli;
    }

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

        bool parsed = true;
        if (option == "--cli") {
            parsed = read_argument(argc, argv, i, args.cli);
        } else if (option == "--runs-root") {
            parsed = read_argument(argc, argv, i, args.runs_root);
        } else if (option == "--run-id") {
            parsed = read_argument(argc, argv, i, args.run_id);
        } else if (option == "--run-dir") {
            parsed = read_argument(argc, argv, i, args.run_dir);
        } else if (option == "--issue-id") {
            parsed = read_argument(argc, argv, i, args.issue_id);
        } else if (option == "--action") {
            parsed = read_argument(argc, argv, i, args.action);
        } else if (option == "--note") {
            parsed = read_argument(argc, argv, i, args.note);
        } else {
            return fail("Unknown option: " + option);
        }

        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    if (args.run_dir.empty() && args.run_id.empty()) {
        usage();
        return 2;
    }
    if (args.run_dir.empty()) {
        args.run_dir = (fs::path(args.runs_root) / args.run_id).string();
    }
    if (!args.issue_id.empty() || !args.action.empty()) {
        if (args.issue_id.empty() || args.action.empty()) {
            return fail("--issue-id and --action must be used together");
        }
    }

    const fs::path run_dir = fs::absolute(args.run_dir);
    const fs::path state_path = run_dir / "run-state.json";
    const fs::path trace_path = run_dir / "trace.jsonl";

    std::ifstream state_input(state_path, std::ios::binary);
    if (!state_input) {
        return fail("Cannot open run state");
    }
    json state;
    state_input >> state;

    std::string plan_relative =
        state.value("approvedPlanArtifact", std::string{});
    if (plan_relative.empty()) {
        plan_relative = state.value("planArtifact", std::string{});
    }
    if (plan_relative.empty()) {
        return fail("Run state has no plan artifact");
    }
    fs::path plan_path = run_dir / plan_relative;

    if (!args.issue_id.empty()) {
        const fs::path approved_path = run_dir / "round-1-approved.json";
        const auto approval = run_tool(
            "approve",
            {"--input", plan_path.string(),
             "--issue-id", args.issue_id,
             "--action", args.action,
             "--output", approved_path.string(),
             "--snapshot-root",
             state.value("snapshotRoot", std::string{}),
             "--note", args.note});
        if (approval.exit_code != 0 || !approval.value.is_object() ||
            !approval.value.value("ok", false)) {
            std::cerr << approval.raw << '\n';
            return fail("Approval failed");
        }

        plan_path = approved_path;
        plan_relative = "round-1-approved.json";
        state["status"] = "approved_ready";
        state["approvedPlanArtifact"] = plan_relative;

        json pending = json::array();
        if (state.contains("pendingApprovals") &&
            state["pendingApprovals"].is_array()) {
            for (const json& item : state["pendingApprovals"]) {
                if (item.value("issueId", std::string{}) != args.issue_id) {
                    pending.push_back(item);
                }
            }
        }
        state["pendingApprovals"] = pending;
        if (!write_json(state_path, state)) {
            return fail("Cannot update run state");
        }
        append_trace(trace_path,
                     {{"step", "approval"},
                      {"ok", true},
                      {"issueId", args.issue_id},
                      {"action", args.action},
                      {"artifact", plan_relative}});
    }

    std::ifstream plan_input(plan_path, std::ios::binary);
    if (!plan_input) {
        return fail("Cannot open run plan");
    }
    json plan;
    plan_input >> plan;
    if (!plan_has_executable_actions(plan)) {
        std::cout << json({
                         {"ok", true},
                         {"status", state.value(
                                        "status", std::string{})},
                         {"pendingApprovals",
                          state.value("pendingApprovals",
                                      json::array())},
                         {"plan", plan_relative},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    if (!args.apply) {
        std::cout << json({
                         {"ok", true},
                         {"dryRun", true},
                         {"status", "ready_to_apply"},
                         {"plan", plan_path.string()},
                         {"snapshotRoot",
                          state.value("snapshotRoot", std::string{})},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    const fs::path rescue =
        run_dir / ("rescue-" + timestamp_suffix());
    const std::vector<std::string> safe_arguments = {
        "--plan", plan_path.string(),
        "--session", state.value("sessionId", std::string{}),
        "--project-id", state.value("projectId", std::string{}),
        "--schematic", state.value("schematicName", std::string{}),
        "--page", state.value("pageName", std::string{}),
        "--project-path", state.value("projectRoot", std::string{}),
        "--snapshot-root", state.value("snapshotRoot", std::string{}),
        "--rescue", rescue.string(),
        "--cli", args.cli,
        "--apply",
    };

    const auto execution = run_tool("safe_run", safe_arguments);
    json execution_value = execution.value;
    if (!execution_value.is_object()) {
        execution_value = {
            {"ok", false},
            {"raw", execution.raw},
            {"exitCode", execution.exit_code},
        };
    }
    if (!write_json(run_dir / "round-1-execution.json",
                    execution_value)) {
        return fail("Cannot write execution artifact");
    }

    const std::string execution_status =
        execution_value.value("status", std::string{});
    state["status"] = execution_status.empty()
                          ? (execution.exit_code == 0 ? "applied" : "failed")
                          : execution_status;
    state["executionArtifact"] = "round-1-execution.json";
    state["rescue"] = rescue.string();
    state["sessionActive"] = execution.exit_code == 0;
    if (!write_json(state_path, state)) {
        return fail("Cannot update run state after execution");
    }
    append_trace(trace_path,
                 {{"step", "execution"},
                  {"ok", execution.exit_code == 0},
                  {"status", state["status"]},
                  {"artifact", "round-1-execution.json"}});

    std::cout << execution_value.dump(2) << '\n';
    return execution.exit_code == 0 ? 0 : 1;
}
