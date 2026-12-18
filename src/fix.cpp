#include <array>
#include <optional>
#include "project_lock.hpp"
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <fcntl.h>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <poll.h>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include <sys/wait.h>
#include <unistd.h>

#include "json.hpp"
#include "eda_cli.hpp"
#include "policy.hpp"
#include "process_timeout.hpp"

namespace {

namespace fs = std::filesystem;
using json = nlohmann::json;

constexpr const char* kSnapshotManifest = ".eda_fixer_snapshot.json";

struct Arguments {
    std::string cli = eda_fixer::default_eda_cli();
    std::string project;
    std::string schematic;
    std::string page;
    std::string runs_root = "runs";
    std::string run_id;
    std::string rollback_run_id;
    std::string diff_run_id;
    std::string resume_run_id;
    std::string report_run_id;
    std::string report_format = "markdown";
    std::string target_net;
    std::string property;
    std::string value;
    std::map<std::string, std::string> selections;
    std::map<std::string, std::string> code_selections;
    std::map<std::string, std::string>
        fingerprint_selections;
    std::size_t history_limit = 10;
    bool apply = false;
    bool safe_auto = false;
    bool status = false;
    bool history = false;
    bool history_limit_set = false;
    bool report_format_set = false;
    bool metrics = false;
    bool metrics_format_set = false;
    std::string metrics_format = "markdown";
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
        << "  fix --history [--runs-root DIR] [--limit N]\n"
        << "  fix --rollback RUN_ID|latest [--runs-root DIR]\n"
        << "  fix --diff RUN_ID|latest [--runs-root DIR]\n"
        << "  fix --report RUN_ID|latest [--runs-root DIR] \\\n"
        << "      [--report-format markdown|json]\n"
        << "  fix --metrics [--runs-root DIR] [--limit N] \\\n"
        << "      [--metrics-format markdown|json]\n"
        << "  fix --resume RUN_ID|latest --apply \\\n"
        << "      [--select ISSUE_ID=ACTION]... [--safe-auto]\n"
        << "  fix --project EPRJ3 [--schematic NAME] [--page NAME] \\\n"
        << "      [--runs-root DIR] [--safe-auto] [--apply] \\\n"
        << "      [--select ISSUE_ID=ACTION]... [--target-net NET] \\\n"
        << "      [--select-code CODE=ACTION]... \\\n"
        << "      [--select-fingerprint FINGERPRINT=ACTION]... \\\n"
        << "      [--property NAME --value VALUE] [--cli PATH]\n"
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

bool has_any_selection(const Arguments& args) {
    return !args.selections.empty() ||
           !args.code_selections.empty() ||
           !args.fingerprint_selections.empty();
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

ProcessResult run_process(const fs::path& executable,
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

    const int descriptor = fileno(pipe);
    const auto started = std::chrono::steady_clock::now();
    auto last_heartbeat = started;
    bool finished = false;
    while (!finished) {
        pollfd item{};
        item.fd = descriptor;
        item.events = POLLIN | POLLHUP;
        const int ready = poll(&item, 1, 1000);
        if (ready < 0) {
            if (errno == EINTR) {
                continue;
            }
            break;
        }
        if (ready == 0) {
            const auto now = std::chrono::steady_clock::now();
            if (now - last_heartbeat >= std::chrono::seconds(5)) {
                const auto elapsed =
                    std::chrono::duration_cast<std::chrono::seconds>(
                        now - started)
                        .count();
                std::cerr << "[fix] waiting for "
                          << executable.filename().string()
                          << " (" << elapsed << "s)\n";
                last_heartbeat = now;
            }
            continue;
        }

        std::array<char, 4096> buffer{};
        const ssize_t count =
            read(descriptor, buffer.data(), buffer.size());
        if (count > 0) {
            result.raw.append(buffer.data(),
                              static_cast<std::size_t>(count));
        } else if (count == 0) {
            finished = true;
        } else if (errno != EAGAIN && errno != EWOULDBLOCK &&
                   errno != EINTR) {
            break;
        }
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
    return run_process(executable_directory() / name, arguments);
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

bool write_json(const fs::path& path, const json& value) {
    std::error_code filesystem_error;
    const fs::path parent = path.parent_path();
    if (!parent.empty()) {
        fs::create_directories(parent, filesystem_error);
        if (filesystem_error) {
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
            return false;
        }
        output << value.dump(2) << '\n';
        output.flush();
        if (!output) {
            output.close();
            fs::remove(temporary, filesystem_error);
            return false;
        }
        output.close();
    }

    const int descriptor = ::open(temporary.c_str(), O_RDONLY);
    if (descriptor < 0) {
        fs::remove(temporary, filesystem_error);
        return false;
    }
    const int sync_result = ::fsync(descriptor);
    ::close(descriptor);
    if (sync_result != 0) {
        fs::remove(temporary, filesystem_error);
        return false;
    }

    fs::rename(temporary, path, filesystem_error);
    if (filesystem_error) {
        fs::remove(temporary, filesystem_error);
        return false;
    }
    if (!parent.empty()) {
        const int directory =
            ::open(parent.c_str(), O_RDONLY | O_DIRECTORY);
        if (directory < 0) {
            return false;
        }
        const int directory_sync = ::fsync(directory);
        ::close(directory);
        if (directory_sync != 0) {
            return false;
        }
    }
    return true;
}

std::string timestamp_suffix() {
    const auto now =
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch())
            .count();
    return std::to_string(now);
}

bool valid_run_id(const std::string& run_id) {
    return !run_id.empty() && run_id != "." && run_id != ".." &&
           run_id.find('/') == std::string::npos &&
           run_id.find('\\') == std::string::npos;
}

struct RunHistoryEntry {
    fs::path directory;
    fs::file_time_type modified;
    json state;
};

std::vector<RunHistoryEntry> discover_runs(const fs::path& root) {
    std::vector<RunHistoryEntry> entries;
    std::error_code error;
    for (const fs::directory_entry& entry :
         fs::directory_iterator(root, error)) {
        if (error || !entry.is_directory()) {
            continue;
        }
        const fs::path state_path =
            entry.path() / "run-state.json";
        std::error_code time_error;
        const fs::file_time_type modified =
            fs::last_write_time(state_path, time_error);
        if (time_error) {
            continue;
        }
        const json state = read_json(state_path);
        if (!state.is_object()) {
            continue;
        }
        entries.push_back({entry.path(), modified, state});
    }
    std::sort(entries.begin(), entries.end(),
              [](const RunHistoryEntry& left,
                 const RunHistoryEntry& right) {
                  const std::string left_id =
                      left.state.value(
                          "runId",
                          left.directory.filename().string());
                  const std::string right_id =
                      right.state.value(
                          "runId",
                          right.directory.filename().string());
                  if (left_id != right_id) {
                      return left_id > right_id;
                  }
                  return left.modified > right.modified;
              });
    return entries;
}

std::string markdown_cell(const std::string& value) {
    std::string result;
    result.reserve(value.size());
    for (char ch : value) {
        if (ch == '|') {
            result += "\\|";
        } else if (ch == '\n' || ch == '\r') {
            result += ' ';
        } else {
            result += ch;
        }
    }
    return result.empty() ? "-" : result;
}

std::string json_string(const json& object, const char* key,
                        const std::string& fallback = {}) {
    if (object.is_object() && object.contains(key) &&
        object[key].is_string()) {
        return object[key].get<std::string>();
    }
    return fallback;
}

bool string_ends_with(const std::string& value,
                      const std::string& suffix) {
    return value.size() >= suffix.size() &&
           value.compare(value.size() - suffix.size(),
                         suffix.size(), suffix) == 0;
}

bool generate_run_report(const fs::path& run_dir,
                         std::string& markdown,
                         std::string& error) {
    const json state = read_json(run_dir / "run-state.json");
    if (!state.is_object()) {
        error = "Cannot read run state for report";
        return false;
    }

    std::string plan_relative =
        json_string(state, "approvedPlanArtifact");
    if (plan_relative.empty()) {
        plan_relative = json_string(state, "planArtifact");
    }
    const std::string detect_relative =
        json_string(state, "detectArtifact");
    const std::string execution_relative =
        json_string(state, "executionArtifact");
    std::map<std::string, json> report_action_map;
    std::vector<fs::path> plan_paths;
    std::error_code plan_error;
    for (const fs::directory_entry& entry :
         fs::directory_iterator(run_dir, plan_error)) {
        if (plan_error || !entry.is_regular_file()) {
            continue;
        }
        const std::string name =
            entry.path().filename().string();
        const bool is_round_artifact =
            name.rfind("round-", 0) == 0 &&
            (string_ends_with(name, "-plan.json") ||
             string_ends_with(name, "-approved.json"));
        if (is_round_artifact) {
            plan_paths.push_back(entry.path());
        }
    }
    std::sort(plan_paths.begin(), plan_paths.end());
    for (const fs::path& plan_path : plan_paths) {
        const json plan = read_json(plan_path);
        if (!plan.is_object() || !plan.contains("actions") ||
            !plan["actions"].is_array()) {
            continue;
        }
        std::string artifact_base =
            plan_path.filename().string();
        const std::string approved_suffix = "-approved.json";
        const std::string plan_suffix = "-plan.json";
        if (string_ends_with(artifact_base, approved_suffix)) {
            artifact_base.erase(
                artifact_base.size() - approved_suffix.size());
        } else if (string_ends_with(artifact_base, plan_suffix)) {
            artifact_base.erase(
                artifact_base.size() - plan_suffix.size());
        }
        for (const json& action : plan["actions"]) {
            const std::string issue_id =
                json_string(action, "issueId");
            json report_action = action;
            report_action["reportRound"] = artifact_base;
            report_action_map.emplace(
                artifact_base + ":" + issue_id,
                std::move(report_action));
        }
    }
    json report_actions = json::array();
    for (const auto& entry : report_action_map) {
        report_actions.push_back(entry.second);
    }
    const json detect =
        detect_relative.empty()
            ? json::object()
            : read_json(run_dir / detect_relative);
    const json execution =
        execution_relative.empty()
            ? json::object()
            : read_json(run_dir / execution_relative);
    const json rollback =
        read_json(run_dir / "rollback.json");

    const std::string run_id =
        json_string(state, "runId",
                    run_dir.filename().string());
    const std::string status =
        json_string(state, "status");
    const bool rolled_back =
        state.value("rolledBack", false) ||
        status == "rolled_back";

    std::ostringstream output;
    output << "# EDA Fixer 修复报告\n\n";
    output << "## 运行摘要\n\n";
    output << "| 字段 | 值 |\n| --- | --- |\n";
    output << "| Run ID | `" << markdown_cell(run_id)
           << "` |\n";
    output << "| 状态 | " << markdown_cell(status) << " |\n";
    output << "| 轮次 | "
           << state.value("round", 1) << " / "
           << state.value("maxRounds", 3) << " |\n";
    output << "| 工程 | "
           << markdown_cell(
                  json_string(state, "projectPath"))
           << " |\n";
    output << "| 已回滚 | "
           << (rolled_back ? "是" : "否") << " |\n";
    output << "| 运行目录 | `"
           << fs::absolute(run_dir).string() << "` |\n\n";

    if (detect.is_object() && detect.contains("summary")) {
        const json& summary = detect["summary"];
        output << "## 检查摘要\n\n";
        output << "- 元件数：" << summary.value("components", 0)
               << "\n";
        output << "- DRC 问题：" << summary.value("drcIssues", 0)
               << "\n";
        output << "- 问题总数：" << summary.value("issues", 0)
               << "\n";
        output << "- 设计诊断："
               << summary.value("designDiagnostics", 0)
               << "\n\n";
    }

    output << "## 问题与动作\n\n";
    output << "| 轮次 / Issue | 类型 | 元件 | 状态 | 动作 | 目标 | 原因 |\n";
    output << "| --- | --- | --- | --- | --- | --- | --- |\n";
    if (!report_actions.empty()) {
        for (const json& action : report_actions) {
            std::string target = "-";
            const std::string selected =
                json_string(action, "selectedAction");
            if (selected == "connect_pin") {
                target = "net=" + json_string(action, "targetNet");
            } else if (selected == "set_property") {
                target =
                    json_string(action, "property") + "=" +
                    json_string(action, "propertyValue");
            } else if (!selected.empty()) {
                target = "primitive";
            }
            output << "| "
                   << markdown_cell(
                          json_string(action, "reportRound"))
                   << " / "
                   << markdown_cell(
                          json_string(action, "issueId"))
                   << " | "
                   << markdown_cell(
                          json_string(action, "code"))
                   << " | "
                   << markdown_cell(
                          json_string(action, "designator"))
                   << " | "
                   << markdown_cell(
                          json_string(action, "status"))
                   << " | "
                   << markdown_cell(selected)
                   << " | " << markdown_cell(target)
                   << " | "
                   << markdown_cell(
                          json_string(action, "reason"))
                   << " |\n";
        }
    } else {
        output << "| - | - | - | - | - | - | 计划文件不可用 |\n";
    }
    output << "\n";

    std::map<std::string, json> coordination_details;
    for (const json& action : report_actions) {
        const std::string group_id =
            json_string(action, "coordinationGroupId");
        if (group_id.empty() ||
            coordination_details.find(group_id) !=
                coordination_details.end()) {
            continue;
        }
        coordination_details[group_id] = {
            {"groupId", group_id},
            {"issueIds",
             action.value("coordinationIssueIds",
                          json::array())},
            {"reason",
             json_string(action, "coordinationReason")},
        };
    }
    if (!coordination_details.empty()) {
        output << "## 协同问题组\n\n";
        output << "| 组 | 关联 Issue | 说明 |\n";
        output << "| --- | --- | --- |\n";
        for (const auto& entry : coordination_details) {
            std::string ids;
            for (const json& id :
                 entry.second.value("issueIds", json::array())) {
                if (!id.is_string()) {
                    continue;
                }
                if (!ids.empty()) {
                    ids += ", ";
                }
                ids += id.get<std::string>();
            }
            output << "| " << markdown_cell(entry.first)
                   << " | " << markdown_cell(ids)
                   << " | "
                   << markdown_cell(entry.second.value(
                          "reason", std::string{}))
                   << " |\n";
        }
        output << "\n";
    }

    if (!report_actions.empty()) {
        for (const json& action : report_actions) {
            if (!action.contains("approval") ||
                !action["approval"].is_object()) {
                continue;
            }
            const json& approval = action["approval"];
            output << "### "
                   << json_string(action, "reportRound")
                   << " / "
                   << json_string(action, "issueId")
                   << " 审批证据\n\n";
            output << "- 选择来源：`"
                   << json_string(approval, "selectionSource", "-")
                   << "`\n";
            output << "- 问题指纹：`"
                   << json_string(action, "fingerprint")
                   << "`\n";
            output << "- 计划哈希：`"
                   << json_string(approval, "planHash")
                   << "`\n";
            output << "- 快照哈希：`"
                   << json_string(approval, "snapshotHash")
                   << "`\n\n";
        }
    }

    output << "## 执行验证\n\n";
    if (execution.is_object() && !execution.empty()) {
        const json apply_result =
            execution.value("applyResult", json::object());
        output << "- DRC 数量：" << execution.value("drcBefore", -1)
               << " → " << execution.value("drcAfter", -1)
               << "\n";
        const json regression =
            execution.value("drcRegression", json::object());
        output << "- 已解决 DRC："
               << regression.value("resolved", json::array()).size()
               << "\n";
        output << "- 持续存在 DRC："
               << regression.value("persisting",
                                   json::array()).size()
               << "\n";
        output << "- 新增 DRC："
               << regression.value("introduced",
                                   json::array()).size()
               << "\n";
        output << "- 目标已解决："
               << (regression.value("targetResolved", false)
                       ? "是"
                       : "否")
               << "\n";
        const json netlist =
            execution.value(
                "netlistVerification",
                apply_result.value("netlistVerification",
                                   json::object()));
        output << "- 网表验证："
               << (netlist.value("ok", false) ? "通过" : "失败")
               << "\n";
        output << "- 非预期网表变化："
               << netlist.value("unexpectedDifferences",
                                json::array()).size()
               << "\n";
        output << "- 缺失预期变化："
               << netlist.value("missingExpectedChanges",
                                json::array()).size()
               << "\n\n";
        if (apply_result.contains("updates") &&
            apply_result["updates"].is_array()) {
            output << "### 执行动作\n\n";
            output << "```json\n"
                   << apply_result["updates"].dump(2)
                   << "\n```\n\n";
        }
        if (apply_result.contains("propertyStates") ||
            apply_result.contains("pinStates")) {
            output << "### 回读状态\n\n";
            output << "```json\n"
                   << json({
                          {"propertyStates",
                           apply_result.value("propertyStates",
                                              json::object())},
                          {"pinStates",
                           apply_result.value("pinStates",
                                              json::object())},
                      }).dump(2)
                   << "\n```\n\n";
        }
    } else {
        output << "当前没有可用的执行记录。\n\n";
    }

    if (rollback.is_object() && !rollback.empty()) {
        output << "## 回滚记录\n\n";
        output << "- Run ID：`"
               << json_string(rollback, "runId")
               << "`\n";
        output << "- rescue：`"
               << json_string(rollback, "rescue")
               << "`\n";
        output << "- 恢复校验："
               << (rollback.value("compare", json::object())
                           .value("identical", false)
                       ? "通过"
                       : "失败")
               << "\n\n";
    } else if (rolled_back) {
        output << "## 回滚记录\n\n运行状态已标记为回滚，"
                  "但未找到 rollback.json。\n\n";
    }

    output << "## 证据文件\n\n";
    output << "- 状态：`" << (run_dir / "run-state.json").string()
           << "`\n";
    output << "- 检测：`"
           << (detect_relative.empty()
                   ? "-"
                   : (run_dir / detect_relative).string())
           << "`\n";
    output << "- 计划：`"
           << (plan_relative.empty()
                   ? "-"
                   : (run_dir / plan_relative).string())
           << "`\n";
    output << "- 执行：`"
           << (execution_relative.empty()
                   ? "-"
                   : (run_dir / execution_relative).string())
           << "`\n";
    output << "- Trace：`" << (run_dir / "trace.jsonl").string()
           << "`\n";

    markdown = output.str();
    std::ofstream report_file(run_dir / "report.md",
                              std::ios::binary);
    if (!report_file) {
        error = "Cannot write report.md";
        return false;
    }
    report_file << markdown;
    report_file.close();

    const json report_summary = {
        {"ok", true},
        {"runId", run_id},
        {"runDirectory", fs::absolute(run_dir).string()},
        {"status", status},
        {"round", state.value("round", 1)},
        {"rolledBack", rolled_back},
        {"detectArtifact", detect_relative},
        {"planArtifact", plan_relative},
        {"executionArtifact", execution_relative},
        {"pendingApprovals",
         state.value("pendingApprovals", json::array())},
        {"actions", report_actions},
        {"coordinationGroups",
         [&coordination_details]() {
             json groups = json::array();
             for (const auto& entry : coordination_details) {
                 groups.push_back(entry.second);
             }
             return groups;
         }()},
        {"execution", execution},
        {"rollback", rollback},
        {"markdown", (run_dir / "report.md").string()},
    };
    if (!write_json(run_dir / "report.json", report_summary)) {
        error = "Cannot write report.json";
        return false;
    }
    return true;
}

bool resolve_report_run(const Arguments& args, fs::path& run_dir,
                        std::string& error) {
    if (args.report_run_id == "latest") {
        const auto runs = discover_runs(args.runs_root);
        if (runs.empty()) {
            error = "No run state was found under " +
                    args.runs_root;
            return false;
        }
        run_dir = runs.front().directory;
    } else {
        if (!valid_run_id(args.report_run_id)) {
            error = "Invalid run ID: " + args.report_run_id;
            return false;
        }
        run_dir = fs::path(args.runs_root) / args.report_run_id;
    }
    run_dir = fs::absolute(run_dir);
    return true;
}

int show_status(const Arguments& args) {
    fs::path run_dir;
    if (!args.run_id.empty()) {
        if (!valid_run_id(args.run_id)) {
            return fail("Invalid run ID: " + args.run_id);
        }
        run_dir = fs::path(args.runs_root) / args.run_id;
    } else {
        const auto runs = discover_runs(args.runs_root);
        if (runs.empty()) {
            return fail("No run state was found under " +
                        args.runs_root);
        }
        run_dir = runs.front().directory;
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
    if (state.value("rolledBack", false) ||
        json_string(state, "status") == "rolled_back") {
        output["rolledBack"] = true;
    }
    std::cout << output.dump(2) << '\n';
    return 0;
}

int show_report(const Arguments& args) {
    if (args.report_format != "markdown" &&
        args.report_format != "json") {
        return fail("--report-format must be markdown or json");
    }
    fs::path run_dir;
    std::string error;
    if (!resolve_report_run(args, run_dir, error)) {
        return fail(error);
    }
    std::string markdown;
    if (!generate_run_report(run_dir, markdown, error)) {
        return fail(error);
    }
    if (args.report_format == "json") {
        const json report = read_json(run_dir / "report.json");
        if (!report.is_object()) {
            return fail("Cannot read generated report.json");
        }
        std::cout << report.dump(2) << '\n';
    } else {
        std::cout << markdown;
    }
    return 0;
}

json count_map_to_json(
    const std::map<std::string, std::size_t>& values) {
    json result = json::object();
    for (const auto& entry : values) {
        result[entry.first] = entry.second;
    }
    return result;
}

int show_metrics(const Arguments& args) {
    if (args.metrics_format != "markdown" &&
        args.metrics_format != "json") {
        return fail("--metrics-format must be markdown or json");
    }

    const auto runs = discover_runs(args.runs_root);
    const std::size_t count =
        std::min(args.history_limit, runs.size());

    std::size_t detected_issues = 0;
    std::size_t drc_issues = 0;
    std::size_t approved_actions = 0;
    std::size_t successful_runs = 0;
    std::size_t rolled_back_runs = 0;
    std::size_t target_resolved_runs = 0;
    std::size_t netlist_pass_runs = 0;
    std::size_t introduced_drc = 0;
    std::size_t resolved_drc = 0;
    std::size_t high_low_enabled_runs = 0;
    std::size_t high_low_diagnostics = 0;
    std::size_t high_low_violating_pairs = 0;
    std::size_t high_low_overlap_pairs = 0;
    std::size_t high_low_unsupported = 0;
    std::size_t poured_grid_fill_count = 0;
    std::size_t primitive_fill_count = 0;
    std::size_t primitive_fill_unsupported = 0;
    std::size_t board_edge_diagnostics = 0;
    std::size_t via_clearance_diagnostics = 0;
    std::size_t via_plane_diagnostics = 0;
    std::size_t duration_samples = 0;
    double duration_total_ms = 0;

    std::map<std::string, std::size_t> issue_counts;
    std::map<std::string, std::size_t> action_counts;
    std::map<std::string, std::size_t> selector_counts;

    for (std::size_t run_index = 0;
         run_index < count; ++run_index) {
        const RunHistoryEntry& run = runs[run_index];
        const json& state = run.state;

        const std::string detect_relative =
            json_string(state, "detectArtifact");
        if (!detect_relative.empty()) {
            const json detect =
                read_json(run.directory / detect_relative);
            if (detect.is_object()) {
                const json summary =
                    detect.value("summary", json::object());
                detected_issues +=
                    summary.value("issues", 0);
                drc_issues +=
                    summary.value("drcIssues", 0);
                if (detect.contains("issues") &&
                    detect["issues"].is_array()) {
                    for (const json& issue : detect["issues"]) {
                        const std::string code = json_string(
                            issue, "code", "UNKNOWN");
                        ++issue_counts[code];
                        if (code == "VIA_CLEARANCE_CONFLICT") {
                            ++via_clearance_diagnostics;
                        } else if (
                            code ==
                            "VIA_PLANE_CLEARANCE_CONFLICT") {
                            ++via_plane_diagnostics;
                        }
                    }
                }
                const json pcb =
                    detect.value("pcb", json::object());
                if (pcb.is_object()) {
                    if (pcb.value(
                            "highLowVoltageEnabled", false)) {
                        ++high_low_enabled_runs;
                    }
                    high_low_diagnostics +=
                        pcb.value(
                            "highLowVoltageDiagnostics", 0);
                    high_low_violating_pairs +=
                        pcb.value(
                            "highLowVoltageViolatingPairs", 0);
                    high_low_overlap_pairs +=
                        pcb.value(
                            "highLowVoltageOverlappingPairs", 0);
                    high_low_unsupported +=
                        pcb.value(
                            "highLowVoltageUnsupportedObjects",
                            0);
                    poured_grid_fill_count +=
                        pcb.value("pouredGridFillCount", 0);
                    primitive_fill_count +=
                        pcb.value("primitiveFillCount", 0);
                    primitive_fill_unsupported +=
                        pcb.value(
                            "primitiveFillUnsupportedCount", 0);
                    board_edge_diagnostics +=
                        pcb.value("boardEdgeDiagnostics", 0);
                }
            }
        }

        std::error_code iteration_error;
        std::map<std::string, json> unique_actions;
        for (const fs::directory_entry& entry :
             fs::directory_iterator(
                 run.directory, iteration_error)) {
            if (iteration_error || !entry.is_regular_file()) {
                continue;
            }
            const std::string name =
                entry.path().filename().string();
            const bool approved =
                string_ends_with(name, "-approved.json");
            const bool planned =
                string_ends_with(name, "-plan.json");
            if (!approved && !planned) {
                continue;
            }
            const json plan = read_json(entry.path());
            if (!plan.is_object() || !plan.contains("actions") ||
                !plan["actions"].is_array()) {
                continue;
            }
            std::string base = name;
            if (approved) {
                base.erase(base.size() - 14);
            } else {
                base.erase(base.size() - 10);
            }
            for (const json& action : plan["actions"]) {
                unique_actions.emplace(
                    base + ":" + json_string(action, "issueId"),
                    action);
                if (action.contains("approval") &&
                    action["approval"].is_object()) {
                    const std::string source =
                        json_string(action["approval"],
                                    "selectionSource", "unknown");
                    ++selector_counts[source];
                }
            }
        }
        for (const auto& entry : unique_actions) {
            const std::string selected =
                json_string(entry.second, "selectedAction");
            if (selected.empty()) {
                continue;
            }
            ++approved_actions;
            ++action_counts[selected];
        }

        const std::string execution_relative =
            json_string(state, "executionArtifact");
        if (!execution_relative.empty()) {
            const json execution =
                read_json(run.directory / execution_relative);
            if (execution.is_object()) {
                const json apply_result =
                    execution.value("applyResult", json::object());
                const json regression =
                    execution.value("drcRegression", json::object());
                if (regression.value("targetResolved", false)) {
                    ++target_resolved_runs;
                }
                introduced_drc +=
                    regression.value("introduced",
                                     json::array()).size();
                resolved_drc +=
                    regression.value("resolved",
                                     json::array()).size();
                const json netlist =
                    execution.value(
                        "netlistVerification",
                        apply_result.value(
                            "netlistVerification",
                            json::object()));
                if (netlist.value("ok", false)) {
                    ++netlist_pass_runs;
                }
            }
        }

        const std::string last_status =
            json_string(state, "lastExecutionStatus");
        if (last_status == "applied_and_verified") {
            ++successful_runs;
        }
        if (state.value("rolledBack", false) ||
            json_string(state, "status") == "rolled_back") {
            ++rolled_back_runs;
        }

        std::ifstream trace(run.directory / "trace.jsonl");
        std::string line;
        while (std::getline(trace, line)) {
            try {
                const json item = json::parse(line);
                if (item.contains("durationMs") &&
                    item["durationMs"].is_number()) {
                    duration_total_ms +=
                        item["durationMs"].get<double>();
                    ++duration_samples;
                }
            } catch (const std::exception&) {
            }
        }
    }

    const double average_duration =
        duration_samples == 0
            ? 0.0
            : duration_total_ms /
                  static_cast<double>(duration_samples);
    const double success_rate =
        count == 0
            ? 0.0
            : 100.0 *
                  static_cast<double>(successful_runs) /
                  static_cast<double>(count);
    const double rollback_rate =
        count == 0
            ? 0.0
            : 100.0 *
                  static_cast<double>(rolled_back_runs) /
                  static_cast<double>(count);

    const json metrics = {
        {"ok", true},
        {"runsRoot", fs::absolute(args.runs_root).string()},
        {"runCount", count},
        {"totals",
         {
             {"detectedIssues", detected_issues},
             {"drcIssues", drc_issues},
             {"approvedActions", approved_actions},
             {"successfulRuns", successful_runs},
             {"rolledBackRuns", rolled_back_runs},
             {"targetResolvedRuns", target_resolved_runs},
             {"netlistPassRuns", netlist_pass_runs},
             {"introducedDrc", introduced_drc},
             {"resolvedDrc", resolved_drc},
         }},
        {"rates",
         {
             {"successPercent", success_rate},
             {"rollbackPercent", rollback_rate},
             {"averageStepDurationMs", average_duration},
         }},
        {"issueTypes", count_map_to_json(issue_counts)},
        {"actionCounts", count_map_to_json(action_counts)},
        {"selectionSources",
         count_map_to_json(selector_counts)},
        {"security",
         {
             {"highLowVoltageEnabledRuns",
              high_low_enabled_runs},
             {"highLowVoltageDiagnostics",
              high_low_diagnostics},
             {"highLowVoltageViolatingPairs",
              high_low_violating_pairs},
             {"highLowVoltageOverlappingPairs",
              high_low_overlap_pairs},
             {"highLowVoltageUnsupportedObjects",
              high_low_unsupported},
             {"pouredGridFillCount",
              poured_grid_fill_count},
             {"primitiveFillCount",
              primitive_fill_count},
             {"primitiveFillUnsupportedCount",
              primitive_fill_unsupported},
             {"boardEdgeDiagnostics",
              board_edge_diagnostics},
             {"viaClearanceDiagnostics",
              via_clearance_diagnostics},
             {"viaPlaneDiagnostics",
              via_plane_diagnostics},
         }},
    };

    std::ostringstream markdown;
    markdown << "# EDA Fixer 运行指标\n\n";
    markdown << "## 总览\n\n";
    markdown << "| 指标 | 值 |\n| --- | ---: |\n";
    markdown << "| 统计运行数 | " << count << " |\n";
    markdown << "| 检测问题数 | " << detected_issues
             << " |\n";
    markdown << "| DRC 问题数 | " << drc_issues << " |\n";
    markdown << "| 已批准动作数 | " << approved_actions
             << " |\n";
    markdown << "| 成功运行数 | " << successful_runs
             << " |\n";
    markdown << "| 自动回滚运行数 | " << rolled_back_runs
             << " |\n";
    markdown << "| 成功率 | " << success_rate << "% |\n";
    markdown << "| 回滚率 | " << rollback_rate << "% |\n";
    markdown << "| 平均步骤耗时 | " << average_duration
             << " ms |\n\n";
    markdown << "## 安全统计\n\n";
    markdown << "| 安全指标 | 值 |\n| --- | ---: |\n";
    markdown << "| 强电/弱电规则启用运行数 | "
             << high_low_enabled_runs << " |\n";
    markdown << "| 强电/弱电问题数 | "
             << high_low_diagnostics << " |\n";
    markdown << "| 强电/弱电违规对象对数 | "
             << high_low_violating_pairs << " |\n";
    markdown << "| 强电/弱电重叠对象对数 | "
             << high_low_overlap_pairs << " |\n";
    markdown << "| 强电/弱电不支持对象数 | "
             << high_low_unsupported << " |\n";
    markdown << "| 网格覆铜填充数 | "
             << poured_grid_fill_count << " |\n";
    markdown << "| PrimitiveFill 铜层填充数 | "
             << primitive_fill_count << " |\n";
    markdown << "| PrimitiveFill 不支持数 | "
             << primitive_fill_unsupported << " |\n";
    markdown << "| 铜到板边问题数 | "
             << board_edge_diagnostics << " |\n";
    markdown << "| 过孔间距问题数 | "
             << via_clearance_diagnostics << " |\n";
    markdown << "| 过孔与覆铜间距问题数 | "
             << via_plane_diagnostics << " |\n\n";
    markdown << "## 问题类型\n\n";
    markdown << "| 类型 | 次数 |\n| --- | ---: |\n";
    for (const auto& entry : issue_counts) {
        markdown << "| " << markdown_cell(entry.first)
                 << " | " << entry.second << " |\n";
    }
    markdown << "\n## 动作与选择来源\n\n";
    markdown << "| 动作 | 次数 |\n| --- | ---: |\n";
    for (const auto& entry : action_counts) {
        markdown << "| " << markdown_cell(entry.first)
                 << " | " << entry.second << " |\n";
    }
    markdown << "\n| 选择来源 | 次数 |\n| --- | ---: |\n";
    for (const auto& entry : selector_counts) {
        markdown << "| " << markdown_cell(entry.first)
                 << " | " << entry.second << " |\n";
    }

    fs::create_directories(args.runs_root);
    const fs::path metrics_json =
        fs::path(args.runs_root) / "metrics.json";
    const fs::path metrics_md =
        fs::path(args.runs_root) / "metrics.md";
    if (!write_json(metrics_json, metrics)) {
        return fail("Cannot write metrics.json");
    }
    std::ofstream markdown_file(metrics_md, std::ios::binary);
    if (!markdown_file) {
        return fail("Cannot write metrics.md");
    }
    markdown_file << markdown.str();

    if (args.metrics_format == "json") {
        std::cout << metrics.dump(2) << '\n';
    } else {
        std::cout << markdown.str();
    }
    return 0;
}

int show_history(const Arguments& args) {
    const auto runs = discover_runs(args.runs_root);
    json items = json::array();
    const std::size_t count =
        std::min(args.history_limit, runs.size());
    for (std::size_t i = 0; i < count; ++i) {
        const RunHistoryEntry& run = runs[i];
        items.push_back({
            {"runId",
             run.state.value("runId",
                             run.directory.filename().string())},
            {"status", run.state.value("status", std::string{})},
            {"round", run.state.value("round", 1)},
            {"projectPath",
             run.state.value("projectPath", std::string{})},
            {"pendingApprovals",
             run.state.value("counts", json::object())
                 .value("pendingApprovals", 0)},
            {"sessionActive",
             run.state.value("sessionActive", false)},
            {"rolledBack",
             run.state.value("rolledBack", false) ||
                 json_string(run.state, "status") ==
                     "rolled_back"},
            {"runDirectory", fs::absolute(run.directory).string()},
        });
    }
    std::cout << json({
                     {"ok", true},
                     {"runsRoot", fs::absolute(args.runs_root).string()},
                     {"count", items.size()},
                     {"runs", items},
                 }).dump(2)
              << '\n';
    return 0;
}

int diff_run(const Arguments& args) {
    fs::path run_dir;
    if (args.diff_run_id == "latest") {
        const auto runs = discover_runs(args.runs_root);
        if (runs.empty()) {
            return fail("No run state was found under " +
                        args.runs_root);
        }
        run_dir = runs.front().directory;
    } else {
        if (!valid_run_id(args.diff_run_id)) {
            return fail("Invalid run ID: " + args.diff_run_id);
        }
        run_dir = fs::path(args.runs_root) / args.diff_run_id;
    }
    run_dir = fs::absolute(run_dir);

    const fs::path state_path = run_dir / "run-state.json";
    const json state = read_json(state_path);
    if (!state.is_object()) {
        return fail("Cannot read run state: " +
                    state_path.string());
    }
    const fs::path project_root =
        state.value("projectRoot", std::string{});
    const fs::path snapshot_root = run_dir / "snapshot";
    if (project_root.empty()) {
        return fail("Run state has no project root");
    }
    if (!fs::is_regular_file(snapshot_root / kSnapshotManifest)) {
        return fail("Run snapshot is missing: " +
                    snapshot_root.string());
    }

    const auto compare = run_tool(
        "snapshot",
        {"compare", "--project", project_root.string(),
         "--root", snapshot_root.string()});
    if (compare.exit_code != 0 || !compare.value.is_object() ||
        !compare.value.value("ok", false)) {
        std::cerr << compare.raw << '\n';
        return fail("Run diff failed");
    }

    std::cout << json({
                     {"ok", true},
                     {"command", "diff"},
                     {"runId",
                      state.value("runId",
                                  run_dir.filename().string())},
                     {"projectRoot", project_root.string()},
                     {"snapshotRoot", snapshot_root.string()},
                     {"rolledBack",
                      state.value("rolledBack", false) ||
                          json_string(state, "status") ==
                              "rolled_back"},
                     {"compare", compare.value},
                 }).dump(2)
              << '\n';
    return 0;
}

int rollback_run(const Arguments& args) {
    fs::path run_dir;
    if (args.rollback_run_id == "latest") {
        const auto runs = discover_runs(args.runs_root);
        if (runs.empty()) {
            return fail("No run state was found under " +
                        args.runs_root);
        }
        run_dir = runs.front().directory;
    } else {
        if (!valid_run_id(args.rollback_run_id)) {
            return fail("Invalid run ID: " +
                        args.rollback_run_id);
        }
        run_dir = fs::path(args.runs_root) /
                  args.rollback_run_id;
    }
    run_dir = fs::absolute(run_dir);

    const fs::path state_path = run_dir / "run-state.json";
    json state = read_json(state_path);
    if (!state.is_object()) {
        return fail("Cannot read run state: " +
                    state_path.string());
    }

    const fs::path transaction_path = run_dir / "transaction.json";
    const bool has_transaction =
        fs::is_regular_file(transaction_path);
    json transaction = json::object();
    if (has_transaction) {
        transaction = read_json(transaction_path);
        if (!transaction.is_object()) {
            return fail(
                "Cannot read transaction journal: " +
                transaction_path.string());
        }
        const std::string transaction_status =
            transaction.value("status", std::string{});
        if (transaction_status != "verified") {
            if (transaction_status == "applying" ||
                transaction_status == "verifying" ||
                transaction_status == "rolling_back") {
                return fail(
                    "Transaction is unfinished; run safe-run "
                    "--recover-transaction " +
                    transaction_path.string());
            }
            return fail(
                "Transaction status does not allow rollback: " +
                transaction_status);
        }
        if (transaction.value(
                "postApplyFingerprint", std::string{}).empty()) {
            return fail(
                "Verified transaction has no post-apply fingerprint");
        }
    }

    const fs::path project_root =
        state.value("projectRoot", std::string{});
    const fs::path snapshot_root = run_dir / "snapshot";
    if (project_root.empty()) {
        return fail("Run state has no project root");
    }
    if (!fs::is_regular_file(snapshot_root / kSnapshotManifest)) {
        return fail("Run snapshot is missing: " +
                    snapshot_root.string());
    }
    if (has_transaction) {
        const fs::path recorded_project =
            transaction.value("projectPath", std::string{});
        std::error_code recorded_error;
        std::error_code state_error;
        if (recorded_project.empty() ||
            fs::weakly_canonical(
                recorded_project, recorded_error) !=
                fs::weakly_canonical(project_root, state_error) ||
            recorded_error || state_error) {
            return fail(
                "Transaction project does not match run state");
        }
    }

    std::optional<eda_fixer::ProjectLock> project_lock;
    if (!eda_fixer::project_lock_held_by_ancestor()) {
        project_lock.emplace(
            project_root,
            eda_fixer::default_project_lock_root(),
            "exclusive",
            "fix:rollback",
            0.0);
        try {
            project_lock->acquire();
        } catch (const std::exception& error) {
            return fail(error.what());
        }
        ::setenv("EDA_FIXER_PROJECT_LOCK_HELD", "1", 1);
    }

    const std::string session_id =
        state.value("sessionId", std::string{});
    if (!session_id.empty()) {
        run_process(fs::path(args.cli),
                    {"session", "close", "--session", session_id,
                     "--destroy"},
                    eda_fixer::subprocess_timeout_seconds(120));
    }
    run_process(
        fs::path(args.cli),
        {"stop"},
        eda_fixer::subprocess_timeout_seconds(120));
    std::this_thread::sleep_for(std::chrono::seconds(3));

    const auto before_rollback = run_tool(
        "snapshot",
        {"compare", "--project", project_root.string(),
         "--root", snapshot_root.string()});
    if (before_rollback.exit_code != 0 ||
        !before_rollback.value.is_object() ||
        !before_rollback.value.value("ok", false)) {
        std::cerr << before_rollback.raw << '\n';
        return fail(
            "Cannot determine project fingerprint before rollback");
    }
    const std::string expected_rollback_fingerprint =
        before_rollback.value.value(
            "projectFingerprint", std::string{});
    if (expected_rollback_fingerprint.empty()) {
        return fail(
            "Snapshot compare did not return a project fingerprint");
    }
    if (has_transaction) {
        const std::string post_apply_fingerprint =
            transaction.value(
                "postApplyFingerprint", std::string{});
        if (expected_rollback_fingerprint !=
            post_apply_fingerprint) {
            return fail(
                "Project changed after the verified repair; "
                "rollback refused to avoid overwriting newer edits");
        }
    }

    const std::string run_id =
        state.value("runId", run_dir.filename().string());
    const fs::path rescue =
        fs::path(project_root.string() + "-rollback-" + run_id +
                 "-" + timestamp_suffix());

    const auto restore = run_tool(
        "snapshot",
        {"restore", "--project", project_root.string(),
         "--root", snapshot_root.string(), "--rescue",
         rescue.string(), "--expect-fingerprint",
         expected_rollback_fingerprint, "--apply"});
    if (restore.exit_code != 0 || !restore.value.is_object() ||
        !restore.value.value("ok", false)) {
        std::cerr << restore.raw << '\n';
        return fail("Rollback restore failed");
    }

    const auto compare = run_tool(
        "snapshot",
        {"compare", "--project", project_root.string(),
         "--root", snapshot_root.string()});
    if (compare.exit_code != 0 || !compare.value.is_object() ||
        !compare.value.value("identical", false)) {
        std::cerr << compare.raw << '\n';
        return fail("Rollback verification failed");
    }

    const json record = {
        {"ok", true},
        {"command", "rollback"},
        {"runId", run_id},
        {"projectRoot", project_root.string()},
        {"snapshotRoot", snapshot_root.string()},
        {"rescue", rescue.string()},
        {"transactionGuard", has_transaction},
        {"expectedRollbackFingerprint",
         expected_rollback_fingerprint},
        {"restoredFingerprint",
         compare.value.value(
             "projectFingerprint", std::string{})},
        {"rolledBackAtUnix",
         std::chrono::duration_cast<std::chrono::seconds>(
             std::chrono::system_clock::now().time_since_epoch())
             .count()},
        {"restore", restore.value},
        {"compare", compare.value},
    };
    if (!write_json(run_dir / "rollback.json", record)) {
        return fail("Rollback succeeded but result artifact could not be written");
    }
    if (has_transaction) {
        transaction["status"] = "rolled_back";
        transaction["rollbackSource"] = "fix:rollback";
        transaction["recoveryVerified"] = true;
        transaction["rollbackArtifact"] = "rollback.json";
        transaction["rolledBackAtUnix"] =
            record.value("rolledBackAtUnix", 0LL);
        transaction["postRollbackFingerprint"] =
            compare.value.value(
                "projectFingerprint", std::string{});
        if (!write_json(transaction_path, transaction)) {
            return fail(
                "Rollback succeeded but transaction journal "
                "could not be updated");
        }
    }
    state["rolledBack"] = true;
    state["rollbackArtifact"] = "rollback.json";
    state["sessionActive"] = false;
    if (!write_json(state_path, state)) {
        return fail("Rollback succeeded but run state could not be updated");
    }
    std::string markdown;
    std::string report_error;
    if (!generate_run_report(
            run_dir, markdown, report_error)) {
        std::cerr << "[fix] report generation failed: "
                  << report_error << '\n';
    }

    std::cout << record.dump(2) << '\n';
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

bool available_nets_contains(const json& pending,
                             const std::string& target_net) {
    if (!pending.contains("availableNets") ||
        !pending["availableNets"].is_array()) {
        return true;
    }
    for (const json& net : pending["availableNets"]) {
        if (net.is_string() &&
            net.get<std::string>() == target_net) {
            return true;
        }
    }
    return false;
}

struct ResolvedSelection {
    std::string action;
    std::string source;
};

bool action_is_available_for_pending(
    const json& pending, const std::string& action) {
    for (const std::string& candidate : action_values(pending)) {
        if (candidate == action) {
            return true;
        }
    }
    return false;
}

bool add_resolved_selection(
    std::map<std::string, ResolvedSelection>& resolved,
    const json& pending, const std::string& action,
    const std::string& source, std::string& error) {
    const std::string issue_id =
        pending.value("issueId", std::string{});
    if (issue_id.empty()) {
        error = "Pending approval has no issue ID";
        return false;
    }
    if (!action_is_available_for_pending(pending, action)) {
        error = "Selected action is not executable for " +
                issue_id + ": " + action;
        return false;
    }
    if (resolved.find(issue_id) != resolved.end()) {
        error = "Issue was selected more than once: " + issue_id;
        return false;
    }
    resolved[issue_id] = {action, source};
    return true;
}

bool resolve_selections(
    const Arguments& args, const json& pending,
    std::map<std::string, ResolvedSelection>& resolved,
    std::string& error) {
    for (const auto& selection : args.selections) {
        const json* match = nullptr;
        for (const json& item : pending) {
            if (item.value("issueId", std::string{}) ==
                selection.first) {
                match = &item;
                break;
            }
        }
        if (match == nullptr) {
            error = "Selected issue is not awaiting approval: " +
                    selection.first;
            return false;
        }
        if (!add_resolved_selection(
                resolved, *match, selection.second,
                "issue-id:" + selection.first, error)) {
            return false;
        }
    }

    for (const auto& selection : args.code_selections) {
        std::vector<const json*> matches;
        for (const json& item : pending) {
            if (item.value("code", std::string{}) ==
                selection.first) {
                matches.push_back(&item);
            }
        }
        if (matches.empty()) {
            error = "No pending issue has code: " +
                    selection.first;
            return false;
        }
        if (matches.size() != 1) {
            std::string ids;
            for (const json* match : matches) {
                if (!ids.empty()) {
                    ids += ", ";
                }
                ids += match->value("issueId", std::string{});
            }
            error = "Issue code is ambiguous; use "
                    "--select-fingerprint: " +
                    selection.first + " matches " + ids;
            return false;
        }
        if (!add_resolved_selection(
                resolved, *matches.front(), selection.second,
                "code:" + selection.first, error)) {
            return false;
        }
    }

    for (const auto& selection : args.fingerprint_selections) {
        const json* match = nullptr;
        std::size_t count = 0;
        for (const json& item : pending) {
            if (item.value("fingerprint", std::string{}) ==
                selection.first) {
                match = &item;
                ++count;
            }
        }
        if (count == 0) {
            error = "No pending issue has fingerprint: " +
                    selection.first;
            return false;
        }
        if (count != 1) {
            error = "Fingerprint matched more than one issue: " +
                    selection.first;
            return false;
        }
        if (!add_resolved_selection(
                resolved, *match, selection.second,
                "fingerprint:" + selection.first, error)) {
            return false;
        }
    }
    return true;
}

std::string prompt_target_net(const json& pending) {
    if (pending.contains("availableNets") &&
        pending["availableNets"].is_array() &&
        !pending["availableNets"].empty()) {
        std::cout << "  Available nets:\n";
        for (const json& net : pending["availableNets"]) {
            if (net.is_string()) {
                std::cout << "    - " << net.get<std::string>()
                          << '\n';
            }
        }
    }
    std::cout << "Target net (exact existing name): ";
    std::string target_net;
    if (!std::getline(std::cin, target_net) ||
        target_net.empty()) {
        std::cout << "No target net; skipping\n";
        return {};
    }
    if (!available_nets_contains(pending, target_net)) {
        std::cout << "Target net is not in the candidate list; skipping\n";
        return {};
    }
    return target_net;
}

int execute_rounds_impl(const Arguments& args,
                        const fs::path& run_dir,
                        int selection_round) {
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
            has_any_selection(args) &&
            state.value("round", 1) == selection_round;
        if (has_any_selection(args) && !use_selections) {
            std::cout << json({
                             {"ok", true},
                             {"status", status},
                             {"message",
                              "Explicit selections apply only to the "
                              "starting approval round"},
                             {"runDirectory", run_dir.string()},
                             {"pendingApprovals", pending},
                         }).dump(2)
                      << '\n';
            return 0;
        }

        std::map<std::string, ResolvedSelection> resolved;
        if (use_selections) {
            std::string selection_error;
            if (!resolve_selections(
                    args, pending, resolved, selection_error)) {
                return fail(selection_error);
            }
        }

        std::size_t approved_count = 0;
        for (const json& item : pending) {
            std::string action;
            std::string target_net;
            std::string property;
            std::string value;
            std::string selection_source;
            if (use_selections) {
                const auto selection =
                    resolved.find(
                        item.value("issueId", std::string{}));
                if (selection != resolved.end()) {
                    action = selection->second.action;
                    selection_source = selection->second.source;
                    if (action == "connect_pin") {
                        target_net = args.target_net;
                        if (!available_nets_contains(
                                item, target_net)) {
                            return fail(
                                "Target net is not available for " +
                                item.value("issueId",
                                           std::string{}));
                        }
                    } else if (action == "set_property") {
                        property = args.property;
                        value = args.value;
                    }
                }
            } else {
                action = choose_action(item);
                selection_source = "interactive";
                if (action == "connect_pin") {
                    target_net = prompt_target_net(item);
                    if (target_net.empty()) {
                        continue;
                    }
                } else if (action == "set_property") {
                    property = "Value";
                    std::cout << "New Value: ";
                    if (!std::getline(std::cin, value) ||
                        value.empty()) {
                        std::cout << "No value; skipping\n";
                        continue;
                    }
                }
            }
            if (action.empty()) {
                continue;
            }
            const std::string coordination_group =
                json_string(item, "coordinationGroupId");
            if (!coordination_group.empty()) {
                std::string grouped_ids;
                const json ids =
                    item.value("coordinationIssueIds",
                               json::array());
                if (ids.is_array()) {
                    for (const json& id : ids) {
                        if (!id.is_string()) {
                            continue;
                        }
                        if (!grouped_ids.empty()) {
                            grouped_ids += ", ";
                        }
                        grouped_ids += id.get<std::string>();
                    }
                }
                std::cerr
                    << "[fix] coordination warning: "
                    << coordination_group
                    << " groups " << grouped_ids
                    << "; review related repairs together\n";
            }
            std::vector<std::string> approval_arguments = {
                "--run-dir", run_dir.string(), "--issue-id",
                item.value("issueId", std::string{}), "--action", action,
                "--note",
                use_selections ? "explicit fix selection"
                               : "interactive fix approval",
                "--selection-source", selection_source,
                "--cli", args.cli,
            };
            if (!target_net.empty()) {
                approval_arguments.push_back("--target-net");
                approval_arguments.push_back(target_net);
            }
            if (!property.empty()) {
                approval_arguments.push_back("--property");
                approval_arguments.push_back(property);
                approval_arguments.push_back("--value");
                approval_arguments.push_back(value);
            }
            const auto approval =
                run_tool("resume", approval_arguments);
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

int execute_rounds(const Arguments& args, const fs::path& run_dir,
                   int selection_round) {
    const int result =
        execute_rounds_impl(args, run_dir, selection_round);
    std::string markdown;
    std::string report_error;
    if (!generate_run_report(
            run_dir, markdown, report_error)) {
        std::cerr << "[fix] report generation failed: "
                  << report_error << '\n';
    }
    return result;
}

int resume_run(const Arguments& args) {
    if (!args.apply) {
        return fail("--resume requires --apply");
    }

    fs::path run_dir;
    if (args.resume_run_id == "latest") {
        const auto runs = discover_runs(args.runs_root);
        if (runs.empty()) {
            return fail("No run state was found under " +
                        args.runs_root);
        }
        run_dir = runs.front().directory;
    } else {
        if (!valid_run_id(args.resume_run_id)) {
            return fail("Invalid run ID: " +
                        args.resume_run_id);
        }
        run_dir = fs::path(args.runs_root) / args.resume_run_id;
    }
    run_dir = fs::absolute(run_dir);

    const fs::path state_path = run_dir / "run-state.json";
    json state = read_json(state_path);
    if (!state.is_object()) {
        return fail("Cannot read run state: " +
                    state_path.string());
    }
    if (state.value("rolledBack", false) ||
        json_string(state, "status") == "rolled_back") {
        return fail("Run has been rolled back and cannot be resumed");
    }
    if (state.value("maxRoundsReached", false)) {
        return fail("Run has reached its maximum round count");
    }
    const std::string status =
        state.value("status", std::string{});
    if (status != "awaiting_approval" &&
        status != "ready_for_auto") {
        return fail("Run is not resumable; current status: " + status);
    }

    const auto context = run_tool(
        "context",
        {"--project", state.value("projectPath", std::string{}),
         "--schematic",
         state.value("schematicName", std::string{}),
         "--page", state.value("pageName", std::string{}),
         "--cli", args.cli});
    if (context.exit_code != 0 || !context.value.is_object() ||
        !context.value.value("ok", false)) {
        std::cerr << context.raw << '\n';
        return fail("Cannot reopen project context");
    }

    state["sessionId"] =
        context.value.value("sessionId", std::string{});
    state["projectId"] =
        context.value.value("projectId", std::string{});
    state["schematicName"] =
        context.value.value("schematicName", std::string{});
    state["pageName"] =
        context.value.value("pageName", std::string{});
    state["pageUuid"] =
        context.value.value("pageUuid", std::string{});
    state["sessionActive"] = true;
    state["lastResumedAtUnix"] =
        std::chrono::duration_cast<std::chrono::seconds>(
            std::chrono::system_clock::now().time_since_epoch())
            .count();
    if (!write_json(state_path, state)) {
        return fail("Cannot update run state after reopening context");
    }

    return execute_rounds(
        args, run_dir, state.value("round", 1));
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
        if (option == "--status") {
            args.status = true;
            continue;
        }
        if (option == "--history") {
            args.history = true;
            continue;
        }
        if (option == "--metrics") {
            args.metrics = true;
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
        } else if (option == "--rollback") {
            parsed = read_argument(
                argc, argv, i, args.rollback_run_id);
        } else if (option == "--diff") {
            parsed = read_argument(
                argc, argv, i, args.diff_run_id);
        } else if (option == "--report") {
            parsed = read_argument(
                argc, argv, i, args.report_run_id);
        } else if (option == "--report-format") {
            parsed = read_argument(
                argc, argv, i, args.report_format);
            if (parsed) {
                args.report_format_set = true;
            }
        } else if (option == "--metrics-format") {
            parsed = read_argument(
                argc, argv, i, args.metrics_format);
            if (parsed) {
                args.metrics_format_set = true;
            }
        } else if (option == "--resume") {
            parsed = read_argument(
                argc, argv, i, args.resume_run_id);
        } else if (option == "--target-net") {
            parsed = read_argument(argc, argv, i, args.target_net);
        } else if (option == "--property") {
            parsed = read_argument(argc, argv, i, args.property);
        } else if (option == "--value") {
            parsed = read_argument(argc, argv, i, args.value);
        } else if (option == "--limit") {
            std::string value;
            parsed = read_argument(argc, argv, i, value);
            if (parsed) {
                try {
                    const int limit = std::stoi(value);
                    if (limit <= 0) {
                        return fail("--limit must be positive");
                    }
                    args.history_limit =
                        static_cast<std::size_t>(limit);
                    args.history_limit_set = true;
                } catch (const std::exception&) {
                    return fail("--limit must be an integer");
                }
            }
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
        } else if (option == "--select-code") {
            std::string selection;
            parsed = read_argument(argc, argv, i, selection);
            if (parsed) {
                const std::size_t separator = selection.find('=');
                if (separator == std::string::npos ||
                    separator == 0 ||
                    separator + 1 >= selection.size()) {
                    return fail(
                        "--select-code must use CODE=ACTION");
                }
                const std::string code =
                    selection.substr(0, separator);
                const std::string action =
                    selection.substr(separator + 1);
                if (!args.code_selections.emplace(code, action).second) {
                    return fail(
                        "Duplicate --select-code for issue code: " +
                        code);
                }
            }
        } else if (option == "--select-fingerprint") {
            std::string selection;
            parsed = read_argument(argc, argv, i, selection);
            if (parsed) {
                const std::size_t separator = selection.rfind('=');
                if (separator == std::string::npos ||
                    separator == 0 ||
                    separator + 1 >= selection.size()) {
                    return fail(
                        "--select-fingerprint must use "
                        "FINGERPRINT=ACTION");
                }
                const std::string fingerprint =
                    selection.substr(0, separator);
                const std::string action =
                    selection.substr(separator + 1);
                if (!args.fingerprint_selections
                         .emplace(fingerprint, action)
                         .second) {
                    return fail(
                        "Duplicate --select-fingerprint");
                }
            }
        } else {
            return fail("Unknown option: " + option);
        }

        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    bool has_connect_selection = false;
    bool has_property_selection = false;
    const auto inspect_selection =
        [&](const auto& selections) {
            for (const auto& selection : selections) {
                has_connect_selection =
                    has_connect_selection ||
                    selection.second == "connect_pin";
                has_property_selection =
                    has_property_selection ||
                    selection.second == "set_property";
            }
        };
    inspect_selection(args.selections);
    inspect_selection(args.code_selections);
    inspect_selection(args.fingerprint_selections);
    if (!args.target_net.empty() && !has_connect_selection) {
        return fail("--target-net requires a connect_pin selection");
    }
    if (has_connect_selection && args.target_net.empty()) {
        return fail("connect_pin requires --target-net");
    }
    if ((!args.property.empty() || !args.value.empty()) &&
        !has_property_selection) {
        return fail(
            "--property and --value require a set_property selection");
    }
    if (has_property_selection &&
        (args.property != "Value" || args.value.empty())) {
        return fail(
            "set_property requires --property Value and --value");
    }

    if (!args.report_run_id.empty()) {
        if (args.status || args.history ||
            !args.diff_run_id.empty() ||
            !args.rollback_run_id.empty() ||
            !args.resume_run_id.empty() || !args.run_id.empty() ||
            !args.project.empty() || !args.schematic.empty() ||
            !args.page.empty() || args.apply || args.safe_auto ||
            has_any_selection(args)) {
            return fail(
                "--report cannot be combined with run or apply options");
        }
        return show_report(args);
    }
    if (args.report_format_set) {
        return fail("--report-format requires --report");
    }

    if (args.metrics) {
        if (args.status || args.history ||
            !args.report_run_id.empty() ||
            !args.diff_run_id.empty() ||
            !args.rollback_run_id.empty() ||
            !args.resume_run_id.empty() || !args.run_id.empty() ||
            !args.project.empty() || !args.schematic.empty() ||
            !args.page.empty() || args.apply || args.safe_auto ||
            has_any_selection(args)) {
            return fail(
                "--metrics cannot be combined with run or apply options");
        }
        return show_metrics(args);
    }
    if (args.metrics_format_set) {
        return fail("--metrics-format requires --metrics");
    }

    if (args.history) {
        if (args.status || !args.rollback_run_id.empty() ||
            !args.diff_run_id.empty() ||
            !args.resume_run_id.empty() ||
            !args.run_id.empty() || args.apply || args.safe_auto ||
            has_any_selection(args)) {
            return fail(
                "--history cannot be combined with run or apply options");
        }
        return show_history(args);
    }
    if (args.history_limit_set) {
        return fail("--limit requires --history");
    }
    if (!args.diff_run_id.empty()) {
        if (args.status || !args.rollback_run_id.empty() ||
            !args.resume_run_id.empty() ||
            !args.run_id.empty() || args.apply || args.safe_auto ||
            has_any_selection(args)) {
            return fail(
                "--diff cannot be combined with run or apply options");
        }
        return diff_run(args);
    }
    if (!args.rollback_run_id.empty()) {
        if (args.status || !args.diff_run_id.empty() ||
            !args.resume_run_id.empty() ||
            !args.run_id.empty() || args.apply ||
            args.safe_auto || has_any_selection(args)) {
            return fail(
                "--rollback cannot be combined with run or apply options");
        }
        return rollback_run(args);
    }
    if (!args.resume_run_id.empty()) {
        if (args.status || !args.diff_run_id.empty() ||
            !args.rollback_run_id.empty() || !args.run_id.empty() ||
            !args.project.empty() || !args.schematic.empty() ||
            !args.page.empty()) {
            return fail(
                "--resume cannot be combined with project or inspection options");
        }
        if (!args.apply) {
            return fail("--resume requires --apply");
        }
        if (has_any_selection(args) && args.safe_auto) {
            return fail(
                "--select cannot be combined with --safe-auto");
        }
        return resume_run(args);
    }
    if (args.status) {
        if (args.apply || args.safe_auto || args.history ||
            !args.diff_run_id.empty() ||
            !args.resume_run_id.empty() ||
            has_any_selection(args)) {
            return fail(
                "--status cannot be combined with apply options");
        }
        return show_status(args);
    }
    if (!args.run_id.empty()) {
        return fail("--run-id requires --status");
    }
    if (has_any_selection(args) && !args.apply) {
        return fail("--select requires --apply");
    }
    if (has_any_selection(args) && args.safe_auto) {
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
        std::string markdown;
        std::string report_error;
        if (!generate_run_report(
                fs::absolute(run_dir), markdown, report_error)) {
            std::cerr << "[fix] report generation failed: "
                      << report_error << '\n';
        }
        std::cout << initial.value.dump(2) << '\n'
                  << "\nPlan created only. Add --apply to execute.\n";
        return 0;
    }

    return execute_rounds(args, fs::absolute(run_dir), 1);
}
