#include "decision_validation.hpp"

#include <algorithm>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

namespace eda_fixer {

namespace {

using json = nlohmann::json;

void require_text(const json& value, const char* field) {
    if (!value.contains(field) || !value[field].is_string() ||
        value[field].get<std::string>().empty()) {
        throw std::runtime_error(
            std::string("decision field is missing: ") + field);
    }
}

bool contains(
    const std::vector<std::string>& values,
    const std::string& target) {
    return std::find(values.begin(), values.end(), target) !=
           values.end();
}

}  // namespace

std::vector<std::string> allowed_decision_actions(
    const std::string& issue_code) {
    if (issue_code == "MISSING_VALUE") {
        return {"set_property", "keep_as_is", "manual_review"};
    }
    if (issue_code == "PIN_NO_NET_NO_NC" ||
        issue_code == "FLOATING_PIN") {
        return {"connect_pin", "set_no_connect", "keep_as_is",
                "manual_review"};
    }
    if (issue_code == "DANGLING_WIRE") {
        return {"remove_dangling_wire", "keep_as_is",
                "manual_review"};
    }
    if (issue_code == "DUPLICATE_DESIGNATOR" ||
        issue_code == "UNASSIGNED_DESIGNATOR" ||
        issue_code == "INVALID_DESIGNATOR") {
        return {"rename_designator", "manual_review"};
    }
    if (issue_code == "MISSING_DECOUPLING" ||
        issue_code == "MISSING_NEARBY_DECOUPLING" ||
        issue_code == "PCB_DECOUPLING_TOO_FAR") {
        return {"suggest_layout_change", "keep_as_is",
                "manual_review"};
    }
    if (issue_code == "DIFF_PAIR_LENGTH_MISMATCH") {
        return {"suggest_layout_change", "keep_as_is",
                "manual_review"};
    }
    if (issue_code == "PCB_ORPHAN_COMPONENT" ||
        issue_code.rfind("DFM_", 0) == 0 ||
        issue_code == "COPPER_BOARD_EDGE_CLEARANCE" ||
        issue_code == "HIGH_LOW_VOLTAGE_CLEARANCE" ||
        issue_code == "VIA_CLEARANCE_CONFLICT" ||
        issue_code == "VIA_PLANE_CLEARANCE_CONFLICT") {
        return {"suggest_layout_change", "keep_as_is",
                "manual_review"};
    }
    if (issue_code == "PULL_DIRECTION_CONFLICT" ||
        issue_code == "MULTIPLE_OUTPUT_DRIVERS" ||
        issue_code == "POWER_NET_UNSOURCED") {
        return {"keep_as_is", "manual_review"};
    }
    return {"keep_as_is", "manual_review"};
}

nlohmann::json validate_llm_decision(
    const nlohmann::json& issue,
    const nlohmann::json& decision) {
    if (!issue.is_object()) {
        throw std::runtime_error("issue must be an object");
    }
    require_text(issue, "code");
    if (!decision.is_object()) {
        throw std::runtime_error("decision must be an object");
    }
    require_text(decision, "decisionSummary");
    require_text(decision, "recommendedCandidateId");
    if (!decision.contains("candidates") ||
        !decision["candidates"].is_array() ||
        decision["candidates"].size() < 2 ||
        decision["candidates"].size() > 3) {
        throw std::runtime_error(
            "decision requires 2 or 3 candidates");
    }
    if (!decision.contains("riskRanking") ||
        !decision["riskRanking"].is_array()) {
        throw std::runtime_error("riskRanking is required");
    }

    const std::string issue_code =
        issue["code"].get<std::string>();
    const auto allowed = allowed_decision_actions(issue_code);

    std::set<std::string> candidate_ids;
    std::set<std::string> ranked_ids;
    json normalized_candidates = json::array();

    for (const json& candidate : decision["candidates"]) {
        if (!candidate.is_object()) {
            throw std::runtime_error("candidate must be an object");
        }
        for (const char* field :
             {"candidateId", "action", "riskLevel", "confidence",
              "reason", "impact"}) {
            require_text(candidate, field);
        }

        const std::string candidate_id =
            candidate["candidateId"].get<std::string>();
        if (candidate_id != "A" && candidate_id != "B" &&
            candidate_id != "C") {
            throw std::runtime_error(
                "candidateId must be A, B, or C");
        }
        if (!candidate_ids.insert(candidate_id).second) {
            throw std::runtime_error("duplicate candidateId");
        }

        const std::string action =
            candidate["action"].get<std::string>();
        if (!contains(allowed, action)) {
            throw std::runtime_error(
                "candidate action is not allowed for issue code: " +
                action);
        }

        const std::string risk =
            candidate["riskLevel"].get<std::string>();
        const std::string confidence =
            candidate["confidence"].get<std::string>();
        if (risk != "low" && risk != "medium" && risk != "high") {
            throw std::runtime_error("invalid riskLevel");
        }
        if (confidence != "low" && confidence != "medium" &&
            confidence != "high") {
            throw std::runtime_error("invalid confidence");
        }

        json normalized = candidate;
        normalized["requiresHumanApproval"] = true;
        normalized["executionAllowed"] = false;
        normalized_candidates.push_back(std::move(normalized));
    }

    const std::string recommended =
        decision["recommendedCandidateId"].get<std::string>();
    if (candidate_ids.count(recommended) == 0) {
        throw std::runtime_error(
            "recommendedCandidateId does not exist");
    }

    for (const json& id : decision["riskRanking"]) {
        if (!id.is_string()) {
            throw std::runtime_error("riskRanking must contain strings");
        }
        const std::string value = id.get<std::string>();
        if (candidate_ids.count(value) == 0) {
            throw std::runtime_error(
                "riskRanking contains unknown candidate");
        }
        if (!ranked_ids.insert(value).second) {
            throw std::runtime_error(
                "riskRanking contains duplicate candidate");
        }
    }
    if (ranked_ids != candidate_ids) {
        throw std::runtime_error(
            "riskRanking must include every candidate exactly once");
    }

    json result = decision;
    result["candidates"] = std::move(normalized_candidates);
    result["executionAllowed"] = false;
    result["manualApprovalRequired"] = true;
    result["issueCode"] = issue_code;
    result["allowedActions"] = allowed;
    return result;
}

}  // namespace eda_fixer
