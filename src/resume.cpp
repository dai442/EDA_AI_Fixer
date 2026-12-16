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

#include "eda_cli.hpp"
#include "json.hpp"
#include "process_timeout.hpp"

namespace {

namespace fs = std::filesystem;
using json = nlohmann::json;

struct Arguments {
    std::string cli = eda_fixer::default_eda_cli();
    std::string runs_root = "runs";
    std::string run_id;
    std::string run_dir;
    std::string issue_id;
    std::string action;
    std::string target_net;
    std::string property;
    std::string value;
    std::string selection_source;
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
        << "         [--issue-id ID --action ACTION] \\\n"
        << "         [--target-net NET] [--note TEXT] \\\n"
        << "         [--property NAME --value VALUE] \\\n"
        << "         [--selection-source TEXT] \\\n"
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

ProcessResult run_executable(const fs::path& executable,
                             const std::vector<std::string>& arguments,
                             int timeout_seconds = 0) {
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
        } else if (option == "--target-net") {
            parsed = read_argument(argc, argv, i, args.target_net);
        } else if (option == "--property") {
            parsed = read_argument(argc, argv, i, args.property);
        } else if (option == "--value") {
            parsed = read_argument(argc, argv, i, args.value);
        } else if (option == "--selection-source") {
            parsed = read_argument(
                argc, argv, i, args.selection_source);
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
    if (!args.target_net.empty() &&
        (args.issue_id.empty() || args.action != "connect_pin")) {
        return fail("--target-net is only valid with connect_pin");
    }
    if (args.action == "connect_pin" &&
        args.target_net.empty()) {
        return fail("connect_pin requires --target-net");
    }
    if (!args.property.empty() || !args.value.empty()) {
        if (args.action != "set_property") {
            return fail(
                "--property and --value require set_property");
        }
        if (args.property != "Value" || args.value.empty()) {
            return fail(
                "set_property requires --property Value "
                "and a non-empty --value");
        }
    }
    if (args.action == "set_property" &&
        (args.property.empty() || args.value.empty())) {
        return fail(
            "set_property requires --property Value and --value");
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
        std::vector<std::string> approval_arguments = {
            "--input", plan_path.string(),
            "--issue-id", args.issue_id,
            "--action", args.action,
            "--output", approved_path.string(),
            "--snapshot-root",
            state.value("snapshotRoot", std::string{}),
            "--note", args.note,
        };
        if (!args.target_net.empty()) {
            approval_arguments.push_back("--target-net");
            approval_arguments.push_back(args.target_net);
        }
        if (!args.property.empty()) {
            approval_arguments.push_back("--property");
            approval_arguments.push_back(args.property);
            approval_arguments.push_back("--value");
            approval_arguments.push_back(args.value);
        }
        if (!args.selection_source.empty()) {
            approval_arguments.push_back("--selection-source");
            approval_arguments.push_back(args.selection_source);
        }
        const auto approval =
            run_tool("approve", approval_arguments);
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
                      {"selectionSource", args.selection_source},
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

    const fs::path project_root =
        state.value("projectRoot", std::string{});
    if (project_root.empty()) {
        return fail("Run state has no project root");
    }
    const fs::path rescue =
        project_root.parent_path() /
        (project_root.filename().string() + "-rescue-" +
         state.value("runId", std::string("run")) + "-" +
         timestamp_suffix());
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
    if (execution_status == "rolled_back") {
        state["rolledBack"] = true;
    }
    state["status"] = execution_status.empty()
                          ? (execution.exit_code == 0 ? "applied" : "failed")
                          : execution_status;
    state["lastExecutionStatus"] = state["status"];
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

    const int current_round = state.value("round", 1);
    const int max_rounds = state.value("maxRounds", 3);
    bool continue_auto = false;
    if (execution.exit_code == 0 && current_round < max_rounds) {
        const int next_round = current_round + 1;
        const std::string round_prefix =
            "round-" + std::to_string(next_round);
        const fs::path detect_all_script =
            find_repo_script("scripts/detect_all.py");
        if (detect_all_script.empty()) {
            return fail(
                "Cannot locate scripts/detect_all.py for multi-PCB detection");
        }
        const std::vector<std::string> detect_arguments = {
            detect_all_script.string(),
            "--project", state.value("projectRoot", std::string{}),
            "--detect-bin", (executable_directory() / "detect").string(),
            "--context-bin", (executable_directory() / "context").string(),
            "--session", state.value("sessionId", std::string{}),
            "--project-id", state.value("projectId", std::string{}),
            "--schematic-name", state.value("schematicName", std::string{}),
            "--page-name", state.value("pageName", std::string{}),
            "--cli", args.cli,
        };

        const ProcessResult next_detect =
            run_executable(
                fs::path(python_executable()),
                detect_arguments,
                eda_fixer::subprocess_timeout_seconds());
        if (next_detect.exit_code == 0 && next_detect.value.is_object() &&
            next_detect.value.value("ok", false)) {
            const std::string detect_artifact =
                round_prefix + "-detect.json";
            if (!write_json(run_dir / detect_artifact,
                            next_detect.value)) {
                return fail("Cannot write next round detection");
            }

            const fs::path next_snapshot =
                run_dir / ("snapshot-" + round_prefix);
            const ProcessResult snapshot = run_tool(
                "snapshot",
                {"create", "--project",
                 state.value("projectRoot", std::string{}), "--target",
                 next_snapshot.string()});

            const ProcessResult next_plan = run_tool(
                "plan", {"--input",
                         (run_dir / detect_artifact).string()});
            if (snapshot.exit_code == 0 &&
                snapshot.value.value("ok", false) &&
                next_plan.exit_code == 0 &&
                next_plan.value.is_object() &&
                next_plan.value.value("ok", false)) {
                const std::string plan_artifact =
                    round_prefix + "-plan.json";
                if (!write_json(run_dir / plan_artifact,
                                next_plan.value)) {
                    return fail("Cannot write next round plan");
                }

                json pending = json::array();
                std::size_t auto_count = 0;
                std::size_t suggestion_count = 0;
                std::size_t blocked_count = 0;
                for (const json& action : next_plan.value["actions"]) {
                    const std::string status =
                        action.value("status", std::string{});
                    if (status == "ready_for_auto") {
                        ++auto_count;
                    } else if (status == "awaiting_approval") {
                        pending.push_back({
                            {"issueId",
                             action.value("issueId", std::string{})},
                            {"code",
                             action.value("code", std::string{})},
                            {"designator",
                             action.value("designator", std::string{})},
                            {"message",
                             action.value("message", std::string{})},
                            {"rule",
                             action.value("rule", std::string{})},
                            {"net",
                             action.value("net", std::string{})},
                            {"uniqueId",
                             action.value("uniqueId",
                                          std::string{})},
                            {"source",
                             action.value("source", std::string{})},
                            {"confidence",
                             action.value("confidence",
                                          std::string{})},
                            {"evidence",
                             action.value("evidence",
                                          json::object())},
                            {"objects",
                             action.value("objects",
                                          json::array())},
                            {"recommendation",
                             action.value("recommendation",
                                          std::string{})},
                            {"primitiveIds",
                             action.value("primitiveIds",
                                          json::array())},
                            {"fingerprint",
                             action.value("fingerprint", std::string{})},
                            {"baseFingerprint",
                             action.value(
                                 "baseFingerprint",
                                 std::string{})},
                            {"pcbIndex",
                             action.contains("pcbIndex")
                                 ? action["pcbIndex"]
                                 : json(nullptr)},
                            {"pcbName",
                             action.value(
                                 "pcbName", std::string{})},
                            {"pcbUuid",
                             action.value(
                                 "pcbUuid", std::string{})},
                            {"pcbScope",
                             action.value(
                                 "pcbScope", std::string{})},
                            {"allowedActions",
                             action.value("allowedActions",
                                          json::array())},
                            {"availableNets",
                             action.value("availableNets",
                                          json::array())},
                            {"coordinationGroupId",
                             action.contains(
                                 "coordinationGroupId")
                                 ? action["coordinationGroupId"]
                                 : json(nullptr)},
                            {"coordinationIssueIds",
                             action.value(
                                 "coordinationIssueIds",
                                 json::array())},
                            {"coordinationReason",
                             action.contains(
                                 "coordinationReason")
                                 ? action["coordinationReason"]
                                 : json(nullptr)},
                        });
                    } else if (status == "suggestion_only") {
                        ++suggestion_count;
                    } else if (status == "blocked") {
                        ++blocked_count;
                    }
                }

                const std::string next_status =
                    !pending.empty()
                        ? "awaiting_approval"
                        : (auto_count > 0 ? "ready_for_auto" : "no_action");
                state["round"] = next_round;
                state["status"] = next_status;
                state["detectArtifact"] = detect_artifact;
                state["planArtifact"] = plan_artifact;
                state["snapshotRoot"] = next_snapshot.string();
                state["pendingApprovals"] = pending;
                state.erase("approvedPlanArtifact");
                state["counts"] = {
                    {"autoActions", auto_count},
                    {"pendingApprovals", pending.size()},
                    {"suggestions", suggestion_count},
                    {"blocked", blocked_count},
                };
                if (!write_json(state_path, state)) {
                    return fail("Cannot update next round state");
                }
                append_trace(trace_path,
                             {{"step", "next-round"},
                              {"ok", true},
                              {"round", next_round},
                              {"status", next_status},
                              {"detectArtifact", detect_artifact},
                              {"planArtifact", plan_artifact},
                              {"snapshotRoot",
                               next_snapshot.string()}});
                execution_value["nextRound"] = {
                    {"round", next_round},
                    {"status", next_status},
                    {"detectArtifact", detect_artifact},
                    {"planArtifact", plan_artifact},
                    {"snapshotRoot", next_snapshot.string()},
                    {"pendingApprovals", pending},
                };
                if (next_status == "ready_for_auto" && args.apply) {
                    continue_auto = true;
                }
            }
        }
    } else if (execution.exit_code == 0 &&
               current_round >= max_rounds) {
        state["maxRoundsReached"] = true;
        if (!write_json(state_path, state)) {
            return fail("Cannot update max-round state");
        }
    }

    if (continue_auto) {
        const auto continuation = run_tool(
            "resume",
            {"--run-dir", run_dir.string(), "--apply", "--cli", args.cli});
        json continuation_value = continuation.value;
        if (!continuation_value.is_object()) {
            continuation_value = {
                {"ok", false},
                {"raw", continuation.raw},
                {"exitCode", continuation.exit_code},
            };
        }
        execution_value["autoContinuation"] = continuation_value;
        append_trace(trace_path,
                     {{"step", "auto-continuation"},
                      {"ok", continuation.exit_code == 0},
                      {"exitCode", continuation.exit_code}});
        if (continuation.exit_code != 0) {
            std::cout << execution_value.dump(2) << '\n';
            return continuation.exit_code;
        }
    }

    std::cout << execution_value.dump(2) << '\n';
    return execution.exit_code == 0 ? 0 : 1;
}
