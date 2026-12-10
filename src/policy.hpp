#pragma once

#include <array>
#include <string>
#include <string_view>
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

enum class ActionTargetKind {
    Component,
    Pin,
    Wire,
    Review,
};

struct RepairActionSpec {
    std::string_view name;
    ActionTargetKind target;
    bool executable;
};

inline constexpr std::array<RepairActionSpec, 9> kRepairActionCatalog{{
    {"rename_designator", ActionTargetKind::Component, true},
    {"connect_pin", ActionTargetKind::Pin, true},
    {"set_no_connect", ActionTargetKind::Pin, true},
    {"remove_dangling_wire", ActionTargetKind::Wire, true},
    {"set_property", ActionTargetKind::Component, false},
    {"request_component_data", ActionTargetKind::Component, false},
    {"review_decoupling", ActionTargetKind::Review, false},
    {"review_component_removal", ActionTargetKind::Review, false},
    {"mark_intentionally_unused", ActionTargetKind::Review, false},
}};

inline const RepairActionSpec* find_repair_action(
    std::string_view name) {
    for (const RepairActionSpec& action : kRepairActionCatalog) {
        if (action.name == name) {
            return &action;
        }
    }
    return nullptr;
}

inline bool is_executable_action(std::string_view name) {
    const RepairActionSpec* action = find_repair_action(name);
    return action != nullptr && action->executable;
}

inline bool action_is_allowed(const PolicyDecision& policy,
                              std::string_view name) {
    for (const std::string& action : policy.allowed_actions) {
        if (std::string_view(action) == name) {
            return true;
        }
    }
    return false;
}

PolicyDecision classify_issue(const std::string& code);
std::string risk_level_name(RiskLevel level);

}  // namespace eda_fixer
