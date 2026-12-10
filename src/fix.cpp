#include <array>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

#include <sys/wait.h>

#include "json.hpp"
#include "policy.hpp"

namespace {

namespace fs = std::filesystem;
using json = nlohmann::json;

struct Arguments {
    std::string cli =
        "/mnt/d/Users/23012/AppData/Local/Programs/lceda-pro/lceda-pro.exe";
    std::string project;
    std::string schematic;
    std::string page;
    std::string runs_root = "runs";
    std::string run_id;
    std::map<std::string, std::string> selections;
    bool apply = false;
    bool safe_auto = false;
    bool status = false;
};

struct ProcessResult {
    int exit_code = -1;
    std::string raw;
    json value;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  fix --status [--runs-root DIR] [--run-id ID]\n"
        << "  fix --project EPRJ3 [--schematic NAME] [--page NAME] \\\n"
        << "      [--runs-root DIR] [--safe-auto] [--apply] \\\n"
        << "      [--select ISSUE_ID=ACTION]... [--cli PATH]\n"
        << "\n"
        << "Without --apply the command only detects and prints the plan.\n"
        << "With --apply, safe actions run automatically; confirm actions\n"
        << "are presented interactively unless --safe-auto is used.\n"
        << "--select bypasses the prompt only for the explicitly named\n"
        << "action in round 1; all other confirm actions are skipped.\n";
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
    command << "timeout -k 10s 120s " << shell_quote(executable.string());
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

json read_json(const fs::path& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return nullptr;
    }
    json value;
    input >> value;
    return value;
}

int show_status(const Arguments& args) {
    fs::path run_dir;
    if (!args.run_id.empty()) {
        run_dir = fs::path(args.runs_root) / args.run_id;
    } else {
        std::error_code error;
        fs::file_time_type latest_time{};
        for (const fs::directory_entry& entry :
             fs::directory_iterator(args.runs_root, error)) {
            if (error || !entry.is_directory()) {
                continue;
            }
            const fs::path state_path =
                entry.path() / "run-state.json";
            std::error_code time_error;
            const fs::file_time_type modified =
                fs::last_write_time(state_path, time_error);
            if (!time_error && (run_dir.empty() ||
                                modified > latest_time)) {
                run_dir = entry.path();
                latest_time = modified;
            }
        }
        if (run_dir.empty()) {
            return fail("No run state was found under " +
                        args.runs_root);
        }
    }

    const fs::path state_path = run_dir / "run-state.json";
    const json state = read_json(state_path);
    if (!state.is_object()) {
        return fail("Cannot read run state: " +
                    state_path.string());
    }

    json output = {
        {"ok", true},
        {"runId", state.value("runId", run_dir.filename().string())},
        {"runDirectory", fs::absolute(run_dir).string()},
        {"status", state.value("status", std::string{})},
        {"round", state.value("round", 1)},
        {"maxRounds", state.value("maxRounds", 3)},
        {"projectPath", state.value("projectPath", std::string{})},
        {"sessionActive", state.value("sessionActive", false)},
        {"pendingApprovals",
         state.value("pendingApprovals", json::array())},
        {"counts", state.value("counts", json::object())},
    };
    if (state.contains("lastExecutionStatus")) {
        output["lastExecutionStatus"] =
            state["lastExecutionStatus"];
    }
    std::cout << output.dump(2) << '\n';
    return 0;
}

std::vector<std::string> action_values(const json& pending) {
    std::vector<std::string> actions;
    if (pending.contains("allowedActions") &&
        pending["allowedActions"].is_array()) {
        for (const json& action : pending["allowedActions"]) {
            if (!action.is_string()) {
                continue;
            }
            const std::string value = action.get<std::string>();
            if (eda_fixer::is_executable_action(value)) {
                actions.push_back(value);
            }
        }
    }
    return actions;
}

std::string choose_action(const json& pending) {
    const auto actions = action_values(pending);
    if (actions.empty()) {
        return {};
    }

    std::cout << "\n[" << pending.value("issueId", std::string{}) << "] "
              << pending.value("code", std::string{}) << " "
              << pending.value("designator", std::string{}) << '\n'
              << "  " << pending.value("message", std::string{}) << '\n';
    for (std::size_t i = 0; i < actions.size(); ++i) {
        std::cout << "  " << (i + 1) << ". " << actions[i] << '\n';
    }
    std::cout << "  0. skip\n"
              << "Choose: ";

    int choice = 0;
    if (!(std::cin >> choice) || choice < 0 ||
        choice > static_cast<int>(actions.size())) {
        std::cin.clear();
        std::cin.ignore(10000, '\n');
        std::cout << "Invalid choice; skipping\n";
        return {};
    }
    std::cin.ignore(10000, '\n');
    if (choice == 0) {
        return {};
    }
    return actions[static_cast<std::size_t>(choice - 1)];
}

int execute_rounds(const Arguments& args, const fs::path& run_dir) {
    const fs::path state_path = run_dir / "run-state.json";
    json state = read_json(state_path);
    if (!state.is_object()) {
        return fail("Cannot read run-state.json");
    }

    for (int loop = 0; loop < 3; ++loop) {
        const std::string status =
            state.value("status", std::string{});
        if (status == "ready_for_auto") {
            const auto result =
                run_tool("resume",
                         {"--run-dir", run_dir.string(), "--apply", "--cli",
                          args.cli});
            std::cout << result.raw << '\n';
            state = read_json(state_path);
            if (!state.is_object()) {
                return fail("Cannot reload run state after auto execution");
            }
            if (result.exit_code != 0) {
                return result.exit_code;
            }
            continue;
        }

        if (status != "awaiting_approval") {
            std::cout << json({
                             {"ok", true},
                             {"status", status},
                             {"runDirectory", run_dir.string()},
                         }).dump(2)
                      << '\n';
            return 0;
        }

        if (args.safe_auto) {
            std::cout << json({
                             {"ok", true},
                             {"status", "awaiting_approval"},
                             {"message",
                              "safe-auto stopped at a confirm issue"},
                             {"runDirectory", run_dir.string()},
                             {"pendingApprovals",
                              state.value("pendingApprovals", json::array())},
                         }).dump(2)
                      << '\n';
            return 0;
        }

        const json pending =
            state.value("pendingApprovals", json::array());
        const bool use_selections =
            !args.selections.empty() &&
            state.value("round", 1) == 1;
        if (!args.selections.empty() && !use_selections) {
            std::cout << json({
                             {"ok", true},
                             {"status", status},
                             {"message",
                              "Explicit selections apply only to round 1"},
                             {"runDirectory", run_dir.string()},
                             {"pendingApprovals", pending},
                         }).dump(2)
                      << '\n';
            return 0;
        }

        if (use_selections) {
            for (const auto& selection : args.selections) {
                const json* selected_issue = nullptr;
                for (const json& item : pending) {
                    if (item.value("issueId", std::string{}) ==
                        selection.first) {
                        selected_issue = &item;
                        break;
                    }
                }
                if (selected_issue == nullptr) {
                    return fail("Selected issue is not awaiting approval: " +
                                selection.first);
                }
                const auto actions = action_values(*selected_issue);
                bool allowed = false;
                for (const std::string& action : actions) {
                    if (action == selection.second) {
                        allowed = true;
                        break;
                    }
                }
                if (!allowed) {
                    return fail("Selected action is not executable for " +
                                selection.first + ": " +
                                selection.second);
                }
            }
        }

        std::size_t approved_count = 0;
        for (const json& item : pending) {
            std::string action;
            if (use_selections) {
                const auto selection =
                    args.selections.find(
                        item.value("issueId", std::string{}));
                if (selection != args.selections.end()) {
                    action = selection->second;
                }
            } else {
                action = choose_action(item);
            }
            if (action.empty()) {
                continue;
            }
            const auto approval = run_tool(
                "resume",
                {"--run-dir", run_dir.string(), "--issue-id",
                 item.value("issueId", std::string{}), "--action", action,
                 "--note",
                 use_selections ? "explicit fix selection"
                                : "interactive fix approval",
                 "--cli", args.cli});
            if (approval.exit_code != 0) {
                std::cerr << approval.raw << '\n';
                continue;
            }
            ++approved_count;
        }

        if (approved_count == 0) {
            std::cout << json({
                             {"ok", true},
                             {"status", "awaiting_approval"},
                             {"message", "No actions approved"},
                             {"runDirectory", run_dir.string()},
                         }).dump(2)
                      << '\n';
            return 0;
        }

        const auto execution =
            run_tool("resume",
                     {"--run-dir", run_dir.string(), "--apply", "--cli",
                      args.cli});
        std::cout << execution.raw << '\n';
        state = read_json(state_path);
        if (!state.is_object()) {
            return fail("Cannot reload run state after execution");
        }
        if (execution.exit_code != 0) {
            return execution.exit_code;
        }
    }

    std::cout << json({
                     {"ok", true},
                     {"status", "max_rounds_reached"},
                     {"runDirectory", run_dir.string()},
                 }).dump(2)
              << '\n';
    return 0;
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
        if (option == "--status") {
            args.status = true;
            continue;
        }
        if (option == "--apply") {
            args.apply = true;
            continue;
        }
        if (option == "--safe-auto") {
            args.safe_auto = true;
            continue;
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
        } else if (option == "--run-id") {
            parsed = read_argument(argc, argv, i, args.run_id);
        } else if (option == "--select") {
            std::string selection;
            parsed = read_argument(argc, argv, i, selection);
            if (parsed) {
                const std::size_t separator = selection.find('=');
                if (separator == std::string::npos ||
                    separator == 0 ||
                    separator + 1 >= selection.size()) {
                    return fail(
                        "--select must use ISSUE_ID=ACTION");
                }
                const std::string issue_id =
                    selection.substr(0, separator);
                const std::string action =
                    selection.substr(separator + 1);
                if (!args.selections.emplace(issue_id, action).second) {
                    return fail(
                        "Duplicate --select for issue: " + issue_id);
                }
            }
        } else {
            return fail("Unknown option: " + option);
        }

        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    if (args.status) {
        if (args.apply || args.safe_auto ||
            !args.selections.empty()) {
            return fail(
                "--status cannot be combined with apply options");
        }
        return show_status(args);
    }
    if (!args.run_id.empty()) {
        return fail("--run-id requires --status");
    }
    if (!args.selections.empty() && !args.apply) {
        return fail("--select requires --apply");
    }
    if (!args.selections.empty() && args.safe_auto) {
        return fail("--select cannot be combined with --safe-auto");
    }

    if (args.project.empty()) {
        usage();
        return 2;
    }

    std::vector<std::string> run_arguments = {
        "--project", args.project, "--runs-root", args.runs_root,
        "--cli", args.cli,
    };
    if (!args.schematic.empty()) {
        run_arguments.push_back("--schematic");
        run_arguments.push_back(args.schematic);
    }
    if (!args.page.empty()) {
        run_arguments.push_back("--page");
        run_arguments.push_back(args.page);
    }

    const auto initial = run_tool("run", run_arguments);
    if (initial.exit_code != 0 || !initial.value.is_object() ||
        !initial.value.value("ok", false)) {
        std::cerr << initial.raw << '\n';
        return fail("Run initialization failed");
    }

    const fs::path run_dir =
        initial.value.value("runDirectory", std::string{});
    if (run_dir.empty()) {
        return fail("Run did not return a run directory");
    }

    if (!args.apply) {
        std::cout << initial.value.dump(2) << '\n'
                  << "\nPlan created only. Add --apply to execute.\n";
        return 0;
    }

    return execute_rounds(args, fs::absolute(run_dir));
}
