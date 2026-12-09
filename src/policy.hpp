#pragma once

#include <string>
#include <vector>

namespace eda_fixer {

enum class RiskLevel {
    Auto,
    Confirm,
    Suggest,
    Refuse,
};

struct PolicyDecision {
    RiskLevel level = RiskLevel::Refuse;
    bool auto_repairable = false;
    bool requires_human_approval = true;
    std::vector<std::string> allowed_actions;
    std::string reason;
};

PolicyDecision classify_issue(const std::string& code);
std::string risk_level_name(RiskLevel level);

}  // namespace eda_fixer
