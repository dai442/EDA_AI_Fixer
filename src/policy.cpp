#include "policy.hpp"

namespace eda_fixer {

std::string risk_level_name(RiskLevel level) {
    switch (level) {
        case RiskLevel::Auto:
            return "auto";
        case RiskLevel::Confirm:
            return "confirm";
        case RiskLevel::Suggest:
            return "suggest";
        case RiskLevel::Refuse:
            return "refuse";
    }
    return "refuse";
}

PolicyDecision classify_issue(const std::string& code) {
    if (code == "DUPLICATE_DESIGNATOR" ||
        code == "UNASSIGNED_DESIGNATOR" ||
        code == "INVALID_DESIGNATOR") {
        return {
            RiskLevel::Auto,
            true,
            false,
            {"rename_designator"},
            "Designator normalization has deterministic postconditions.",
        };
    }

    if (code == "FLOATING_PIN") {
        return {
            RiskLevel::Confirm,
            false,
            true,
            {"connect_pin", "set_no_connect"},
            "Connecting or marking a floating pin changes electrical intent "
            "and needs human approval.",
        };
    }

    if (code == "DANGLING_WIRE") {
        return {
            RiskLevel::Confirm,
            false,
            true,
            {"remove_dangling_wire"},
            "Removing the exact wire reported by DRC changes electrical "
            "intent and needs human approval.",
        };
    }

    if (code == "MISSING_VALUE" ||
        code == "COMPONENT_DETAIL_UNAVAILABLE") {
        return {
            RiskLevel::Suggest,
            false,
            true,
            {"set_property", "request_component_data"},
            "The correct replacement value or missing data is not inferable, "
            "so it must be reviewed manually.",
        };
    }

    if (code == "MISSING_DECOUPLING") {
        return {
            RiskLevel::Suggest,
            false,
            true,
            {"review_decoupling"},
            "The system can recommend decoupling review but must not add "
            "components.",
        };
    }

    if (code == "ISOLATED_COMPONENT" ||
        code == "UNUSED_COMPONENT") {
        return {
            RiskLevel::Suggest,
            false,
            true,
            {"review_component_removal", "mark_intentionally_unused"},
            "The system can recommend component review but must not delete "
            "components.",
        };
    }

    return {
        RiskLevel::Refuse,
        false,
        true,
        {},
        "The issue is unknown or has no unique safe repair.",
    };
}

}  // namespace eda_fixer
