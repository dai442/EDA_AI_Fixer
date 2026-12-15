#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

#include "decision_validation.hpp"
#include "json.hpp"
#include "llm_provider.hpp"

namespace {

using json = nlohmann::json;

struct Arguments {
    std::string issue_file;
    std::string issue_id;
    std::string request;
    std::string model_name;
    std::string decision_file;
    std::string candidate_id;
    std::string context_file;
    std::string reflection_file;
    std::string image_file;
    bool list_models = false;
    bool compare_all = false;
    bool dry_run_request = false;
    bool visual_review = false;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  decide --issue-file FILE [--issue-id ID] \\\n"
        << "         [--context-file FILE] [--dry-run-request] \\\n"
        << "         [--decision-file FILE --candidate-id A|B|C] \\\n"
        << "         [--request TEXT] [--model NAME] [--compare-all]\n"
        << "  decide --reflection-file FILE [--model NAME] \\\n"
        << "         [--dry-run-request]\n"
        << "  decide --issue-file FILE --image-file FILE \\\n"
        << "         --visual-review [--model NAME] [--dry-run-request]\n"
        << "  decide --list-models\n";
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

json read_json_file(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open JSON file: " + path);
    }
    json document;
    input >> document;
    return document;
}

std::string read_binary_file(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open binary file: " + path);
    }
    return std::string(
        std::istreambuf_iterator<char>(input),
        std::istreambuf_iterator<char>());
}

std::string base64_encode(const std::string& input) {
    static constexpr char table[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string output;
    output.reserve(((input.size() + 2) / 3) * 4);
    for (std::size_t index = 0; index < input.size(); index += 3) {
        const unsigned char first =
            static_cast<unsigned char>(input[index]);
        const unsigned char second =
            index + 1 < input.size()
                ? static_cast<unsigned char>(input[index + 1])
                : 0;
        const unsigned char third =
            index + 2 < input.size()
                ? static_cast<unsigned char>(input[index + 2])
                : 0;
        const unsigned int value =
            (static_cast<unsigned int>(first) << 16) |
            (static_cast<unsigned int>(second) << 8) |
            static_cast<unsigned int>(third);
        output.push_back(table[(value >> 18) & 0x3F]);
        output.push_back(table[(value >> 12) & 0x3F]);
        output.push_back(
            index + 1 < input.size() ? table[(value >> 6) & 0x3F] : '=');
        output.push_back(
            index + 2 < input.size() ? table[value & 0x3F] : '=');
    }
    return output;
}

std::string image_mime_type(const std::string& path) {
    std::string lower = path;
    std::transform(
        lower.begin(), lower.end(), lower.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
    if (lower.size() >= 4 &&
        lower.compare(lower.size() - 4, 4, ".jpg") == 0) {
        return "image/jpeg";
    }
    if (lower.size() >= 5 &&
        lower.compare(lower.size() - 5, 5, ".jpeg") == 0) {
        return "image/jpeg";
    }
    return "image/png";
}

json select_issue(const json& document, const std::string& issue_id) {
    if (!document.contains("issues") || !document["issues"].is_array()) {
        if (!document.is_object()) {
            throw std::runtime_error("issue document must be an object");
        }
        return document;
    }

    const json& issues = document["issues"];
    if (issue_id.empty()) {
        if (issues.size() != 1) {
            throw std::runtime_error(
                "issue file contains multiple issues; use --issue-id");
        }
        return issues[0];
    }

    for (const json& issue : issues) {
        if (!issue.is_object()) {
            continue;
        }
        if (issue.value("issueId", std::string{}) == issue_id ||
            issue.value("fingerprint", std::string{}) == issue_id) {
            return issue;
        }
    }
    throw std::runtime_error("issue id not found: " + issue_id);
}

json parse_tool_arguments(const json& value) {
    if (value.is_object()) {
        return value;
    }
    if (value.is_string()) {
        return json::parse(value.get<std::string>());
    }
    throw std::runtime_error("tool arguments are not JSON");
}

json extract_tool_call(
    const json& response,
    const std::string& expected_name) {
    if (!response.is_object()) {
        throw std::runtime_error("model response is not an object");
    }
    if (!response.contains("choices") ||
        !response["choices"].is_array() ||
        response["choices"].empty()) {
        throw std::runtime_error("response has no choices");
    }
    const json& choice = response["choices"][0];
    if (!choice.is_object() || !choice.contains("message") ||
        !choice["message"].is_object()) {
        throw std::runtime_error("response choice has no message object");
    }
    const json& message = choice["message"];
    if (!message.contains("tool_calls") ||
        !message["tool_calls"].is_array() ||
        message["tool_calls"].empty()) {
        throw std::runtime_error("response has no tool call");
    }
    const json& call = message["tool_calls"][0];
    if (!call.is_object() || !call.contains("function") ||
        !call["function"].is_object()) {
        throw std::runtime_error(
            "tool call has no valid function object");
    }
    const json& function = call["function"];
    if (!function.contains("name") ||
        !function["name"].is_string() ||
        function["name"].get<std::string>() != expected_name) {
        throw std::runtime_error("unexpected function call");
    }
    if (!function.contains("arguments")) {
        throw std::runtime_error("tool call has no arguments");
    }
    return parse_tool_arguments(function["arguments"]);
}

json extract_decision(const json& response) {
    return extract_tool_call(response, "rank_repairs");
}

struct VerifiedDecision {
    bool ok = false;
    json decision = json::object();
    long long duration_ms = 0;
    std::string error;
    std::string raw;
};

VerifiedDecision request_verified_decision(
    const eda_fixer::LlmModelConfig& model,
    const json& issue,
    const json& request,
    int max_attempts = 2) {
    VerifiedDecision output;
    for (int attempt = 0; attempt < max_attempts; ++attempt) {
        const auto result =
            eda_fixer::post_chat_completion(model, request);
        output.duration_ms += result.duration_ms;
        output.raw = result.raw;
        if (!result.ok) {
            output.error = result.error;
            return output;
        }
        try {
            output.decision =
                eda_fixer::validate_llm_decision(
                    issue, extract_decision(result.body));
            output.ok = true;
            output.error.clear();
            return output;
        } catch (const std::exception& error) {
            output.error = error.what();
        }
    }
    return output;
}

VerifiedDecision request_verified_reflection(
    const eda_fixer::LlmModelConfig& model,
    const json& request,
    int max_attempts = 2);

json decision_tool() {
    return {
        {"type", "function"},
        {"function",
         {
             {"name", "rank_repairs"},
             {"description",
              "Rank two or three candidate repair strategies for one "
              "deterministically detected EDA issue. Never claim a repair "
              "was executed and never invent targets or component values."},
             {"parameters",
              {
                  {"type", "object"},
                  {"additionalProperties", false},
                  {"properties",
                   {
                       {"decisionSummary", {{"type", "string"}}},
                       {"evidenceUsed",
                        {{"type", "array"},
                         {"items", {{"type", "string"}}}}},
                       {"contextGaps",
                        {{"type", "array"},
                         {"items", {{"type", "string"}}}}},
                       {"recommendedCandidateId",
                        {{"type", "string"},
                         {"enum", json::array({"A", "B", "C"})}}},
                       {"riskRanking",
                        {{"type", "array"},
                         {"items", {{"type", "string"}}},
                         {"minItems", 2},
                         {"maxItems", 3}}},
                       {"candidates",
                        {{"type", "array"},
                         {"minItems", 2},
                         {"maxItems", 3},
                         {"items",
                          {
                              {"type", "object"},
                              {"additionalProperties", false},
                              {"properties",
                               {
                                   {"candidateId",
                                    {{"type", "string"},
                                     {"enum", json::array({"A", "B", "C"})}}},
                                   {"action",
                                    {{"type", "string"},
                                     {"enum",
                                      json::array({
                                          "set_property", "connect_pin",
                                          "set_no_connect",
                                          "remove_dangling_wire",
                                          "rename_designator",
                                          "suggest_layout_change",
                                          "keep_as_is", "manual_review"})}}},
                                   {"riskLevel",
                                    {{"type", "string"},
                                     {"enum",
                                      json::array({"low", "medium", "high"})}}},
                                   {"confidence",
                                    {{"type", "string"},
                                     {"enum",
                                      json::array({"low", "medium", "high"})}}},
                                   {"reason", {{"type", "string"}}},
                                   {"impact", {{"type", "string"}}},
                               }},
                              {"required",
                               json::array({
                                   "candidateId", "action", "riskLevel",
                                   "confidence", "reason", "impact"})},
                          }}}},
                   }},
                  {"required",
                   json::array({
                       "decisionSummary", "recommendedCandidateId",
                       "riskRanking", "candidates"})},
              }},
         }},
    };
}

json reflection_tool() {
    return {
        {"type", "function"},
        {"function",
         {
             {"name", "diagnose_repair_failure"},
             {"description",
              "Diagnose why a deterministic EDA repair transaction "
              "failed or rolled back. Use only the supplied run "
              "artifacts. Never claim an automatic retry or repair."},
             {"parameters",
              {
                  {"type", "object"},
                  {"additionalProperties", false},
                  {"properties",
                   {
                       {"rootCause",
                        {{"type", "string"},
                         {"maxLength", 500}}},
                       {"failureStage",
                        {{"type", "string"},
                         {"maxLength", 100}}},
                       {"evidence",
                        {{"type", "array"},
                         {"items",
                          {{"type", "string"},
                           {"maxLength", 140}}},
                         {"maxItems", 6}}},
                       {"contextGaps",
                        {{"type", "array"},
                         {"items",
                          {{"type", "string"},
                           {"maxLength", 140}}},
                         {"maxItems", 4}}},
                       {"retryRecommended",
                        {{"type", "boolean"}}},
                       {"recommendedNextActions",
                        {{"type", "array"},
                         {"items",
                          {{"type", "string"},
                           {"maxLength", 180}}},
                         {"maxItems", 5}}},
                   }},
                  {"required",
                   json::array({
                       "rootCause", "failureStage", "evidence",
                       "retryRecommended",
                       "recommendedNextActions"})},
              }},
         }},
    };
}

json reflection_request_body(
    const eda_fixer::LlmModelConfig& model,
    const json& reflection_context,
    const std::string& request) {
    return {
        {"model", model.model},
        {"temperature", 0},
        {"messages",
         json::array({
             {{"role", "system"},
              {"content",
               "你是一个 EDA 修复执行复盘助手。只分析给定的运行产物，"
               "返回一次 diagnose_repair_failure 工具调用。先读取 "
               "outcome：如果 outcome=success，这是成功执行的验收复盘，"
               "不要诊断失败；rootCause 写“本次修复执行成功，无失败根因”，"
               "failureStage 写“无（本次执行成功）”，retryRecommended=false，"
               "evidence 总结写盘成功和问题变化，下一步给人工验收建议。"
               "成功执行后 comparison.identical=false 表示预期修改已发生，"
               "绝不能当作快照一致性失败。只有 outcome 为 rolled_back 或 "
               "failed 时才分析失败根因。请使用"
               "工程师容易理解的简体中文：rootCause 用 80-180 字先给"
               "结论再解释原因；failureStage 用不超过 30 字的中文短语；"
               "evidence 给 3-6 条短证据，每条不超过 80 字；"
               "recommendedNextActions 给 2-5 条人工可执行的下一步；"
               "contextGaps 最多 3 条。不要复制原始 JSON、整段字段路径、"
               "长数组或完整哈希。区分内存状态与磁盘写入状态，但用"
               "自然语言表达。禁止自动重试，也不要声称已经重试或修改。"
               "所有后续操作必须等待人工确认。"}},
             {{"role", "user"},
              {"content",
               json({
                   {"userRequest", request},
                   {"reflectionContext", reflection_context},
                   {"constraints",
                    {
                        {"automaticRetryAllowed", false},
                        {"requiresHumanApproval", true},
                        {"readOnly", true},
                    }},
               }).dump()}},
         })},
        {"tools", json::array({reflection_tool()})},
        {"tool_choice",
         {{"type", "function"},
          {"function",
           {{"name", "diagnose_repair_failure"}}}}},
    };
}

std::string clip_utf8(
    const std::string& value,
    std::size_t max_code_points) {
    std::size_t index = 0;
    std::size_t count = 0;
    while (index < value.size() && count < max_code_points) {
        const unsigned char ch =
            static_cast<unsigned char>(value[index]);
        std::size_t width = 1;
        if ((ch & 0xE0) == 0xC0) {
            width = 2;
        } else if ((ch & 0xF0) == 0xE0) {
            width = 3;
        } else if ((ch & 0xF8) == 0xF0) {
            width = 4;
        }
        if (index + width > value.size()) {
            width = 1;
        }
        index += width;
        ++count;
    }
    if (index >= value.size()) {
        return value;
    }
    std::string result = value.substr(0, index);
    while (!result.empty() &&
           (result.back() == ' ' || result.back() == '\n' ||
            result.back() == '\t' || result.back() == '\r')) {
        result.pop_back();
    }
    result += "…";
    return result;
}

json clip_string_list(
    const json& values,
    std::size_t max_items,
    std::size_t max_code_points) {
    json result = json::array();
    for (const json& item : values) {
        if (result.size() >= max_items) {
            break;
        }
        result.push_back(
            clip_utf8(item.get<std::string>(), max_code_points));
    }
    return result;
}

json visual_tool() {
    return {
        {"type", "function"},
        {"function",
         {
             {"name", "review_visual_evidence"},
             {"description",
              "Review a local schematic or PCB image for one "
              "deterministically detected issue. This is advisory "
              "visual evidence only and never authorizes an edit."},
             {"parameters",
              {
                  {"type", "object"},
                  {"additionalProperties", false},
                  {"properties",
                   {
                       {"verdict",
                        {{"type", "string"},
                         {"enum",
                          json::array({
                              "supports", "contradicts",
                              "uncertain"})}}},
                       {"observations",
                        {{"type", "array"},
                         {"minItems", 1},
                         {"maxItems", 5},
                         {"items",
                          {{"type", "string"},
                           {"maxLength", 120}}}}},
                       {"concerns",
                        {{"type", "array"},
                         {"maxItems", 4},
                         {"items",
                          {{"type", "string"},
                           {"maxLength", 120}}}}},
                       {"confidence",
                        {{"type", "string"},
                         {"enum",
                          json::array({
                              "low", "medium", "high"})}}},
                   }},
                  {"required",
                   json::array({
                       "verdict", "observations", "confidence"})},
              }},
         }},
    };
}

json visual_request_body(
    const eda_fixer::LlmModelConfig& model,
    const json& issue,
    const std::string& image_data_url,
    const std::string& request) {
    const json text_payload = {
        {"userRequest", request},
        {"issue", issue},
        {"policy",
         {
             {"readOnly", true},
             {"visualOnly", true},
             {"requiresHumanApproval", true},
             {"doNotInventTargets", true},
             {"doNotInventRepairs", true},
         }},
    };
    return {
        {"model", model.model},
        {"temperature", 0},
        {"messages",
         json::array({
             {{"role", "system"},
              {"content",
               "你是 EDA 视觉复核助手。只判断给定局部截图是否支持"
               "确定性检测给出的问题，不能发明网络、位号、元件参数"
               "或修复命令。必须返回一次 review_visual_evidence "
               "工具调用。verdict 只能是 supports、contradicts 或 "
               "uncertain；observations 写 1-5 条简短中文观察，每条"
               "不超过 60 字；concerns 可写最多 3 条；confidence "
               "只能是 low、medium、high。图片不清或缺少定位信息时"
               "必须返回 uncertain。禁止声称已修改工程。"}},
             {{"role", "user"},
              {"content",
               json::array({
                   {{"type", "text"},
                    {"text", text_payload.dump()}},
                   {{"type", "image_url"},
                    {"image_url", {{"url", image_data_url}}}},
               })}},
         })},
        {"tools", json::array({visual_tool()})},
        {"tool_choice",
         {{"type", "function"},
          {"function",
           {{"name", "review_visual_evidence"}}}}},
    };
}

json validate_visual_review(const json& raw) {
    if (!raw.is_object()) {
        throw std::runtime_error(
            "visual review result must be an object");
    }
    if (!raw.contains("verdict") || !raw["verdict"].is_string()) {
        throw std::runtime_error(
            "visual review verdict is required");
    }
    const std::string verdict = raw["verdict"].get<std::string>();
    if (verdict != "supports" && verdict != "contradicts" &&
        verdict != "uncertain") {
        throw std::runtime_error(
            "visual review verdict is invalid");
    }
    if (!raw.contains("observations") ||
        !raw["observations"].is_array() ||
        raw["observations"].empty()) {
        throw std::runtime_error(
            "visual review observations are required");
    }
    for (const json& item : raw["observations"]) {
        if (!item.is_string()) {
            throw std::runtime_error(
                "visual review observations must be strings");
        }
    }
    if (raw.contains("concerns")) {
        if (!raw["concerns"].is_array()) {
            throw std::runtime_error(
                "visual review concerns must be an array");
        }
        for (const json& item : raw["concerns"]) {
            if (!item.is_string()) {
                throw std::runtime_error(
                    "visual review concerns must be strings");
            }
        }
    }
    if (!raw.contains("confidence") ||
        !raw["confidence"].is_string()) {
        throw std::runtime_error(
            "visual review confidence is required");
    }
    const std::string confidence =
        raw["confidence"].get<std::string>();
    if (confidence != "low" && confidence != "medium" &&
        confidence != "high") {
        throw std::runtime_error(
            "visual review confidence is invalid");
    }

    json result = raw;
    result["observations"] =
        clip_string_list(raw["observations"], 5, 100);
    if (raw.contains("concerns")) {
        result["concerns"] =
            clip_string_list(raw["concerns"], 4, 100);
    }
    result["requiresManualReview"] = true;
    result["executionAllowed"] = false;
    result["automaticExecutionAllowed"] = false;
    result["readOnly"] = true;
    return result;
}

VerifiedDecision request_verified_visual(
    const eda_fixer::LlmModelConfig& model,
    const json& request,
    int max_attempts = 2) {
    VerifiedDecision output;
    for (int attempt = 0; attempt < max_attempts; ++attempt) {
        const auto result =
            eda_fixer::post_chat_completion(model, request);
        output.duration_ms += result.duration_ms;
        output.raw = result.raw;
        if (!result.ok) {
            output.error = result.error;
            return output;
        }
        try {
            output.decision = validate_visual_review(
                extract_tool_call(
                    result.body, "review_visual_evidence"));
            output.ok = true;
            output.error.clear();
            return output;
        } catch (const std::exception& error) {
            output.error = error.what();
        }
    }
    return output;
}

json validate_reflection(const json& raw) {
    if (!raw.is_object()) {
        throw std::runtime_error(
            "reflection result must be an object");
    }
    const auto require_text =
        [&](const char* field) {
            if (!raw.contains(field) || !raw[field].is_string() ||
                raw[field].get<std::string>().empty()) {
                throw std::runtime_error(
                    std::string("reflection field is missing: ") +
                    field);
            }
        };
    require_text("rootCause");
    require_text("failureStage");
    if (!raw.contains("evidence") || !raw["evidence"].is_array()) {
        throw std::runtime_error(
            "reflection evidence must be an array");
    }
    for (const json& item : raw["evidence"]) {
        if (!item.is_string()) {
            throw std::runtime_error(
                "reflection evidence must contain strings");
        }
    }
    if (!raw.contains("retryRecommended") ||
        !raw["retryRecommended"].is_boolean()) {
        throw std::runtime_error(
            "reflection retryRecommended must be boolean");
    }
    if (!raw.contains("recommendedNextActions") ||
        !raw["recommendedNextActions"].is_array()) {
        throw std::runtime_error(
            "reflection recommendedNextActions must be an array");
    }
    for (const json& item : raw["recommendedNextActions"]) {
        if (!item.is_string()) {
            throw std::runtime_error(
                "reflection next actions must contain strings");
        }
    }
    if (raw.contains("contextGaps")) {
        if (!raw["contextGaps"].is_array()) {
            throw std::runtime_error(
                "reflection contextGaps must be an array");
        }
        for (const json& item : raw["contextGaps"]) {
            if (!item.is_string()) {
                throw std::runtime_error(
                    "reflection contextGaps must contain strings");
            }
        }
    }
    json result = raw;
    result["rootCause"] = clip_utf8(
        raw["rootCause"].get<std::string>(), 260);
    result["failureStage"] = clip_utf8(
        raw["failureStage"].get<std::string>(), 80);
    result["evidence"] =
        clip_string_list(raw["evidence"], 6, 120);
    result["recommendedNextActions"] =
        clip_string_list(
            raw["recommendedNextActions"], 5, 140);
    if (raw.contains("contextGaps")) {
        result["contextGaps"] =
            clip_string_list(raw["contextGaps"], 4, 120);
    }
    result["requiresHumanApproval"] = true;
    result["automaticRetryAllowed"] = false;
    return result;
}

VerifiedDecision request_verified_reflection(
    const eda_fixer::LlmModelConfig& model,
    const json& request,
    int max_attempts) {
    VerifiedDecision output;
    for (int attempt = 0; attempt < max_attempts; ++attempt) {
        const auto result =
            eda_fixer::post_chat_completion(model, request);
        output.duration_ms += result.duration_ms;
        output.raw = result.raw;
        if (!result.ok) {
            output.error = result.error;
            return output;
        }
        try {
            output.decision = validate_reflection(
                extract_tool_call(
                    result.body, "diagnose_repair_failure"));
            output.ok = true;
            output.error.clear();
            return output;
        } catch (const std::exception& error) {
            output.error = error.what();
        }
    }
    return output;
}

json request_body(
    const eda_fixer::LlmModelConfig& model,
    const json& issue,
    const std::string& request,
    const json& agent_context) {
    const std::string issue_code =
        issue.value("code", std::string{});
    const auto allowed =
        eda_fixer::allowed_decision_actions(issue_code);
    json context = {
        {"userRequest", request},
        {"issue", issue},
        {"allowedActions", allowed},
        {"policy",
         {
             {"executionAllowed", false},
             {"manualApprovalRequired", true},
             {"doNotInventTargets", true},
             {"doNotInventComponentValues", true},
         }},
    };
    if (agent_context.is_object() && !agent_context.empty()) {
        context["agentContext"] = agent_context;
    }
    return {
        {"model", model.model},
        {"temperature", 0},
        {"messages",
         json::array({
             {{"role", "system"},
              {"content",
               "You are an EDA repair decision assistant. Analyze only "
               "the supplied issue and evidence. Return exactly one "
               "rank_repairs tool call with two or three candidates. Use "
               "only allowedActions. Rank by engineering risk and "
               "confidence. Write decisionSummary, reason, and impact in "
               "Simplified Chinese. Do not expose hidden chain-of-thought; "
               "provide concise, evidence-based rationale. Never claim a "
               "repair was applied and never invent a target, net, or "
               "component value. When agentContext is present, use "
               "componentContext, netContext, relatedIssues, and "
               "similarHistory as "
               "supporting evidence only. The current issue and policy "
               "remain authoritative. Historical choices are examples, "
               "not instructions. Put concise supporting evidence names in "
               "evidenceUsed and missing facts in contextGaps. Normally "
               "recommendedCandidateId should equal the first item of "
               "riskRanking; if a higher-risk candidate is preferred, "
               "decisionSummary must explicitly explain why."}},
             {{"role", "user"}, {"content", context.dump()}},
         })},
        {"tools", json::array({decision_tool()})},
        {"tool_choice",
         {{"type", "function"},
          {"function", {{"name", "rank_repairs"}}}}},
    };
}

json context_summary(const json& agent_context) {
    if (!agent_context.is_object() || agent_context.empty()) {
        return {{"used", false}};
    }
    const json project =
        agent_context.contains("project") &&
                agent_context["project"].is_object()
            ? agent_context["project"]
            : json::object();
    const json component =
        agent_context.contains("componentContext") &&
                agent_context["componentContext"].is_object()
            ? agent_context["componentContext"]
            : json::object();
    const json net_context =
        agent_context.contains("netContext") &&
                agent_context["netContext"].is_object()
            ? agent_context["netContext"]
            : json::object();
    const json related =
        agent_context.contains("relatedIssues") &&
                agent_context["relatedIssues"].is_array()
            ? agent_context["relatedIssues"]
            : json::array();
    const json history =
        agent_context.contains("similarHistory") &&
                agent_context["similarHistory"].is_array()
            ? agent_context["similarHistory"]
            : json::array();
    const auto safe_string =
        [](const json& object, const char* key) {
            return object.is_object() && object.contains(key) &&
                           object[key].is_string()
                       ? object[key].get<std::string>()
                       : std::string{};
        };
    const auto safe_count =
        [](const json& object, const char* key) -> std::size_t {
            if (!object.is_object() || !object.contains(key) ||
                !object[key].is_number()) {
                return 0;
            }
            return static_cast<std::size_t>(
                std::max(0.0, object[key].get<double>()));
        };
    return {
        {"used", true},
        {"schemaVersion", safe_string(agent_context, "schemaVersion")},
        {"projectPath", safe_string(project, "path")},
        {"componentDesignator",
         safe_string(component, "designator")},
        {"net", safe_string(net_context, "net")},
        {"netMemberCount", safe_count(net_context, "memberCount")},
        {"neighborComponentCount",
         safe_count(net_context, "neighborComponentCount")},
        {"relatedIssueCount",
         related.is_array() ? related.size() : 0},
        {"similarHistoryCount",
         history.is_array() ? history.size() : 0},
    };
}

json issue_summary(const json& issue) {
    std::string designator =
        issue.value("designator", std::string{});
    if (designator.empty() &&
        issue.contains("evidence") &&
        issue["evidence"].is_object()) {
        const json& evidence = issue["evidence"];
        designator =
            evidence.value("designator", std::string{});
        if (designator.empty()) {
            const std::string power_pin =
                evidence.value("powerPin", std::string{});
            const std::size_t dot = power_pin.find('.');
            if (dot != std::string::npos) {
                designator = power_pin.substr(0, dot);
            }
        }
    }
    return {
        {"code", issue.value("code", std::string{})},
        {"designator", designator},
        {"pcbName", issue.value("pcbName", std::string{})},
        {"fingerprint", issue.value("fingerprint", std::string{})},
        {"inferredIntent", issue.value("inferredIntent", std::string{})},
    };
}

json reflection_summary(const json& reflection_context) {
    const json run =
        reflection_context.is_object() &&
                reflection_context.contains("run") &&
                reflection_context["run"].is_object()
            ? reflection_context["run"]
            : json::object();
    const json failure =
        reflection_context.is_object() &&
                reflection_context.contains("failure") &&
                reflection_context["failure"].is_object()
            ? reflection_context["failure"]
            : json::object();
    const auto safe_string =
        [](const json& object, const char* key) {
            return object.is_object() && object.contains(key) &&
                           object[key].is_string()
                       ? object[key].get<std::string>()
                       : std::string{};
        };
    return {
        {"runId", safe_string(run, "runId")},
        {"runStatus", safe_string(run, "status")},
        {"outcome",
         safe_string(reflection_context, "outcome")},
        {"lastExecutionStatus",
         safe_string(run, "lastExecutionStatus")},
        {"failureStage", safe_string(failure, "stage")},
        {"rolledBack",
         failure.is_object() && failure.contains("rolledBack") &&
             failure["rolledBack"].is_boolean()
                 ? failure["rolledBack"].get<bool>()
                 : false},
    };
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
        if (option == "--list-models") {
            args.list_models = true;
            continue;
        }
        if (option == "--compare-all") {
            args.compare_all = true;
            continue;
        }
        if (option == "--dry-run-request") {
            args.dry_run_request = true;
            continue;
        }
        if (option == "--visual-review") {
            args.visual_review = true;
            continue;
        }

        bool parsed = true;
        if (option == "--issue-file") {
            parsed = read_argument(argc, argv, i, args.issue_file);
        } else if (option == "--issue-id") {
            parsed = read_argument(argc, argv, i, args.issue_id);
        } else if (option == "--request") {
            parsed = read_argument(argc, argv, i, args.request);
        } else if (option == "--model") {
            parsed = read_argument(argc, argv, i, args.model_name);
        } else if (option == "--decision-file") {
            parsed = read_argument(argc, argv, i, args.decision_file);
        } else if (option == "--candidate-id") {
            parsed = read_argument(argc, argv, i, args.candidate_id);
        } else if (option == "--context-file") {
            parsed = read_argument(argc, argv, i, args.context_file);
        } else if (option == "--reflection-file") {
            parsed = read_argument(
                argc, argv, i, args.reflection_file);
        } else if (option == "--image-file") {
            parsed = read_argument(
                argc, argv, i, args.image_file);
        } else {
            return fail("Unknown option: " + option);
        }
        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    std::vector<eda_fixer::LlmModelConfig> models;
    eda_fixer::LlmModelConfig selected_model;
    try {
        models = eda_fixer::load_llm_models();
        selected_model =
            eda_fixer::find_llm_model(models, args.model_name);
    } catch (const std::exception& error) {
        return fail(std::string("Model configuration failed: ") +
                    error.what());
    }

    if (args.list_models) {
        json output = json::array();
        for (const auto& model : models) {
            output.push_back({
                {"name", model.name},
                {"baseUrl", model.base_url},
                {"model", model.model},
                {"apiKeyEnv", model.api_key_env},
            });
        }
        std::cout << json({
                         {"ok", true},
                         {"models", output},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    if (!args.reflection_file.empty()) {
        if (!args.issue_file.empty()) {
            return fail(
                "--reflection-file cannot be combined with --issue-file");
        }
        json reflection_context;
        try {
            reflection_context =
                read_json_file(args.reflection_file);
            if (!reflection_context.is_object()) {
                throw std::runtime_error(
                    "reflection file must contain a JSON object");
            }
        } catch (const std::exception& error) {
            return fail(std::string("Reflection loading failed: ") +
                        error.what());
        }
        const json request = reflection_request_body(
            selected_model, reflection_context, args.request);
        if (args.dry_run_request) {
            std::cout << json({
                             {"ok", true},
                             {"mode", "reflection-dry-run"},
                             {"model", selected_model.name},
                             {"modelId", selected_model.model},
                             {"reflection",
                              reflection_summary(reflection_context)},
                             {"request", request},
                         }).dump(2)
                      << '\n';
            return 0;
        }
        const auto result =
            request_verified_reflection(selected_model, request);
        if (!result.ok) {
            if (!result.raw.empty()) {
                std::cerr << result.raw << '\n';
            }
            return fail(selected_model.name +
                        " reflection request failed: " +
                        result.error);
        }
        std::cout << json({
                         {"ok", true},
                         {"mode", "reflection"},
                         {"model", selected_model.name},
                         {"durationMs", result.duration_ms},
                         {"reflection",
                          reflection_summary(reflection_context)},
                         {"diagnosis", result.decision},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    if (args.issue_file.empty()) {
        usage();
        return 2;
    }

    json issue;
    try {
        issue = select_issue(
            read_json_file(args.issue_file), args.issue_id);
    } catch (const std::exception& error) {
        return fail(std::string("Issue loading failed: ") +
                    error.what());
    }

    if (!args.image_file.empty() && !args.visual_review) {
        return fail("--image-file requires --visual-review");
    }
    if (args.visual_review) {
        if (args.image_file.empty()) {
            return fail("--visual-review requires --image-file");
        }
        std::string image_bytes;
        try {
            image_bytes = read_binary_file(args.image_file);
            if (image_bytes.size() < 8) {
                throw std::runtime_error("image file is empty");
            }
            if (image_bytes.size() > 8 * 1024 * 1024) {
                throw std::runtime_error(
                    "image file exceeds 8 MiB");
            }
        } catch (const std::exception& error) {
            return fail(std::string("Image loading failed: ") +
                        error.what());
        }
        const std::string data_url =
            "data:" + image_mime_type(args.image_file) +
            ";base64," + base64_encode(image_bytes);
        const json request = visual_request_body(
            selected_model, issue, data_url, args.request);
        if (args.dry_run_request) {
            std::cout << json({
                             {"ok", true},
                             {"mode", "visual-review-dry-run"},
                             {"model", selected_model.name},
                             {"modelId", selected_model.model},
                             {"issue", issue_summary(issue)},
                             {"imageBytes", image_bytes.size()},
                             {"request", request},
                         }).dump(2)
                      << '\n';
            return 0;
        }
        const auto result =
            request_verified_visual(selected_model, request);
        if (!result.ok) {
            if (!result.raw.empty()) {
                std::cerr << result.raw << '\n';
            }
            return fail(selected_model.name +
                        " visual review failed: " +
                        result.error);
        }
        std::cout << json({
                         {"ok", true},
                         {"mode", "visual-review"},
                         {"model", selected_model.name},
                         {"durationMs", result.duration_ms},
                         {"issue", issue_summary(issue)},
                         {"imageBytes", image_bytes.size()},
                         {"visualReview", result.decision},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    if (!args.decision_file.empty()) {
        try {
            if (args.candidate_id.empty()) {
                throw std::runtime_error(
                    "candidate id is required for validation mode");
            }
            json document = read_json_file(args.decision_file);
            json decision =
                document.contains("decision") &&
                        document["decision"].is_object()
                    ? document["decision"]
                    : document;
            const json normalized =
                eda_fixer::validate_llm_decision(issue, decision);
            const std::string candidate_id = args.candidate_id;
            const json* selected = nullptr;
            for (const json& candidate : normalized["candidates"]) {
                if (candidate.value("candidateId", std::string{}) ==
                    candidate_id) {
                    selected = &candidate;
                    break;
                }
            }
            if (selected == nullptr) {
                throw std::runtime_error(
                    "selected candidate does not exist");
            }
            std::cout << json({
                             {"ok", true},
                             {"mode", "selection"},
                             {"issue", issue_summary(issue)},
                             {"selectedCandidateId", candidate_id},
                             {"selectedCandidate", *selected},
                             {"decision", normalized},
                             {"manualApprovalRequired", true},
                             {"executionAllowed", false},
                         }).dump(2)
                      << '\n';
            return 0;
        } catch (const std::exception& error) {
            return fail(std::string("Selection validation failed: ") +
                        error.what());
        }
    }

    json agent_context = json::object();
    if (!args.context_file.empty()) {
        try {
            agent_context = read_json_file(args.context_file);
            if (!agent_context.is_object()) {
                throw std::runtime_error(
                    "context file must contain a JSON object");
            }
        } catch (const std::exception& error) {
            return fail(std::string("Context loading failed: ") +
                        error.what());
        }
    }

    if (args.dry_run_request) {
        std::cout << json({
                         {"ok", true},
                         {"mode", "dry-run-request"},
                         {"model", selected_model.name},
                         {"modelId", selected_model.model},
                         {"context", context_summary(agent_context)},
                         {"request",
                          request_body(
                              selected_model, issue, args.request,
                              agent_context)},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    if (args.compare_all) {
        json comparisons = json::array();
        for (const auto& model : models) {
            json item = {
                {"name", model.name},
                {"model", model.model},
                {"baseUrl", model.base_url},
            };
            try {
                const auto result = request_verified_decision(
                    model,
                    issue,
                    request_body(
                        model, issue, args.request, agent_context));
                item["durationMs"] = result.duration_ms;
                if (!result.ok) {
                    item["ok"] = false;
                    item["error"] = result.error;
                } else {
                    item["ok"] = true;
                    item["decision"] = result.decision;
                }
            } catch (const std::exception& error) {
                item["ok"] = false;
                item["error"] = error.what();
            }
            comparisons.push_back(std::move(item));
        }
        std::cout << json({
                         {"ok", true},
                         {"mode", "comparison"},
                         {"issue", issue_summary(issue)},
                         {"context", context_summary(agent_context)},
                         {"models", comparisons},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    const auto result = request_verified_decision(
        selected_model,
        issue,
        request_body(
            selected_model, issue, args.request, agent_context));
    if (!result.ok) {
        if (!result.raw.empty()) {
            std::cerr << result.raw << '\n';
        }
        return fail(selected_model.name + " request failed after retry: " +
                    result.error);
    }

    std::cout << json({
                     {"ok", true},
                     {"mode", "decision"},
                     {"model", selected_model.name},
                     {"durationMs", result.duration_ms},
                     {"issue", issue_summary(issue)},
                     {"context", context_summary(agent_context)},
                     {"decision", result.decision},
                 }).dump(2)
              << '\n';
    return 0;
}
