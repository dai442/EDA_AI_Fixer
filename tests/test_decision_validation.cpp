#include <iostream>
#include <stdexcept>

#include "decision_validation.hpp"
#include "json.hpp"

using json = nlohmann::json;

int main() {
    const json missing_issue = {
        {"code", "MISSING_VALUE"},
        {"designator", "R1"},
    };
    const json valid = {
        {"decisionSummary", "建议补齐参数，但需人工确认"},
        {"recommendedCandidateId", "A"},
        {"riskRanking", json::array({"A", "B", "C"})},
        {"candidates", json::array({
            {
                {"candidateId", "A"},
                {"action", "set_property"},
                {"riskLevel", "low"},
                {"confidence", "medium"},
                {"reason", "已有明确参数来源"},
                {"impact", "补齐 BOM 参数"},
            },
            {
                {"candidateId", "B"},
                {"action", "manual_review"},
                {"riskLevel", "low"},
                {"confidence", "medium"},
                {"reason", "人工确认参数"},
                {"impact", "不自动修改"},
            },
            {
                {"candidateId", "C"},
                {"action", "keep_as_is"},
                {"riskLevel", "medium"},
                {"confidence", "low"},
                {"reason", "可能不需要参数"},
                {"impact", "保持现状"},
            },
        })},
    };

    const json normalized =
        eda_fixer::validate_llm_decision(missing_issue, valid);
    if (normalized.value("executionAllowed", true) ||
        !normalized.value("manualApprovalRequired", false)) {
        std::cerr << "decision safety gates missing\n";
        return 1;
    }

    json invalid_action = valid;
    invalid_action["candidates"][0]["action"] = "suggest_layout_change";
    bool rejected = false;
    try {
        eda_fixer::validate_llm_decision(missing_issue, invalid_action);
    } catch (const std::runtime_error&) {
        rejected = true;
    }
    if (!rejected) {
        std::cerr << "invalid action was accepted\n";
        return 1;
    }

    const json pin_issue = {{"code", "PIN_NO_NET_NO_NC"}};
    json pin_decision = valid;
    pin_decision["candidates"][0]["action"] = "connect_pin";
    eda_fixer::validate_llm_decision(pin_issue, pin_decision);

    json bad_rank = valid;
    bad_rank["riskRanking"] = json::array({"A", "B"});
    rejected = false;
    try {
        eda_fixer::validate_llm_decision(missing_issue, bad_rank);
    } catch (const std::runtime_error&) {
        rejected = true;
    }
    if (!rejected) {
        std::cerr << "incomplete ranking was accepted\n";
        return 1;
    }

    std::cout << "decision validation tests passed\n";
    return 0;
}
