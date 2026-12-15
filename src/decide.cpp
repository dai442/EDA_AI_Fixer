#include <algorithm>
#include <cstdlib>
#include <fstream>
#include <iostream>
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
    bool list_models = false;
    bool compare_all = false;
    bool dry_run_request = false;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  decide --issue-file FILE [--issue-id ID] \\\n"
        << "         [--context-file FILE] [--dry-run-request] \\\n"
        << "         [--decision-file FILE --candidate-id A|B|C] \\\n"
        << "         [--request TEXT] [--model NAME] [--compare-all]\n"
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

json extract_decision(const json& response) {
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
        function["name"].get<std::string>() != "rank_repairs") {
        throw std::runtime_error("unexpected function call");
    }
    if (!function.contains("arguments")) {
        throw std::runtime_error("tool call has no arguments");
    }
    return parse_tool_arguments(function["arguments"]);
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
