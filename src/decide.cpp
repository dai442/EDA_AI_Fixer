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
    bool list_models = false;
    bool compare_all = false;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  decide --issue-file FILE [--issue-id ID] \\\n"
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
        throw std::runtime_error("cannot open issue file: " + path);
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
    if (!response.contains("choices") ||
        !response["choices"].is_array() ||
        response["choices"].empty()) {
        throw std::runtime_error("response has no choices");
    }
    const json& message = response["choices"][0]["message"];
    if (!message.contains("tool_calls") ||
        !message["tool_calls"].is_array() ||
        message["tool_calls"].empty()) {
        throw std::runtime_error("response has no tool call");
    }
    const json& call = message["tool_calls"][0];
    if (call.value("function", json::object())
            .value("name", std::string{}) != "rank_repairs") {
        throw std::runtime_error("unexpected function call");
    }
    return parse_tool_arguments(call["function"]["arguments"]);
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
    const std::string& request) {
    const std::string issue_code =
        issue.value("code", std::string{});
    const auto allowed =
        eda_fixer::allowed_decision_actions(issue_code);
    const json context = {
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
               "component value."}},
             {{"role", "user"}, {"content", context.dump()}},
         })},
        {"tools", json::array({decision_tool()})},
        {"tool_choice",
         {{"type", "function"},
          {"function", {{"name", "rank_repairs"}}}}},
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

    if (args.compare_all) {
        json comparisons = json::array();
        for (const auto& model : models) {
            json item = {
                {"name", model.name},
                {"model", model.model},
                {"baseUrl", model.base_url},
            };
            try {
                const auto result = eda_fixer::post_chat_completion(
                    model, request_body(model, issue, args.request));
                item["durationMs"] = result.duration_ms;
                if (!result.ok) {
                    item["ok"] = false;
                    item["error"] = result.error;
                } else {
                    item["ok"] = true;
                    item["decision"] = eda_fixer::validate_llm_decision(
                        issue, extract_decision(result.body));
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
                         {"models", comparisons},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    const auto result = eda_fixer::post_chat_completion(
        selected_model,
        request_body(selected_model, issue, args.request));
    if (!result.ok) {
        if (!result.raw.empty()) {
            std::cerr << result.raw << '\n';
        }
        return fail(selected_model.name + " request failed: " +
                    result.error);
    }

    try {
        const json decision = eda_fixer::validate_llm_decision(
            issue, extract_decision(result.body));
        std::cout << json({
                         {"ok", true},
                         {"mode", "decision"},
                         {"model", selected_model.name},
                         {"durationMs", result.duration_ms},
                         {"issue", issue_summary(issue)},
                         {"decision", decision},
                     }).dump(2)
                  << '\n';
    } catch (const std::exception& error) {
        return fail(std::string("Decision validation failed: ") +
                    error.what());
    }
    return 0;
}
