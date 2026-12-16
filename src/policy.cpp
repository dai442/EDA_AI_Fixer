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

    if (code == "MISSING_NEARBY_DECOUPLING") {
        return {
            RiskLevel::Suggest,
            false,
            true,
            {"review_decoupling_placement"},
            "Decoupling placement must be reviewed manually.",
        };
    }

    if (code == "PULL_DIRECTION_CONFLICT") {
        return {
            RiskLevel::Suggest,
            false,
            true,
            {"review_pull_network"},
            "The resistor network may be intentional and requires review.",
        };
    }

    if (code == "HIGH_LOW_VOLTAGE_CLEARANCE") {
        return {
            RiskLevel::Refuse,
            false,
            true,
            {},
            "High-voltage and low-voltage copper clearance is "
            "insufficient; PCB prototyping is blocked for safety "
            "review.",
        };
    }

    if (code == "VIA_PLANE_CLEARANCE_CONFLICT") {
        return {
            RiskLevel::Refuse,
            false,
            true,
            {},
            "Via-to-plane clearance violations require manual review.",
        };
    }

    if (code == "COPPER_BOARD_EDGE_CLEARANCE") {
        return {
            RiskLevel::Suggest,
            false,
            true,
            {"review_board_edge_clearance"},
            "Copper-to-board-edge spacing requires manual review.",
        };
    }

    if (code == "DFM_VIA_IN_PAD" || code == "DFM_THIN_TRACE" || code == "POWER_TRACE_TOO_NARROW" || code == "PCB_DECOUPLING_TOO_FAR" || code == "DFM_BLIND_VIA" || code == "PCB_ORPHAN_COMPONENT" || code == "DIFF_PAIR_LENGTH_MISMATCH") {
        return {
            RiskLevel::Suggest,
            false,
            true,
            {"review_dfm_process"},
            "DFM process-cost findings require engineering review.",
        };
    }

    if (code == "VIA_CLEARANCE_CONFLICT") {
        return {
            RiskLevel::Refuse,
            false,
            true,
            {},
            "Different-net via clearance violations require manual review.",
        };
    }

    if (code == "MULTIPLE_OUTPUT_DRIVERS") {
        return {
            RiskLevel::Refuse,
            false,
            true,
            {},
            "Multiple output drivers on one net have no safe automatic repair.",
        };
    }

    if (code == "POWER_NET_UNSOURCED") {
        return {
            RiskLevel::Suggest,
            false,
            true,
            {"review_power_source"},
            "The power source or power flag must be confirmed manually.",
        };
    }

    if (code == "PIN_NO_NET_NO_NC") {
        return {
            RiskLevel::Confirm,
            false,
            true,
            {"connect_pin", "set_no_connect"},
            "The pin must be reviewed and either connected or marked NC "
            "with explicit human approval.",
        };
    }

    if (code == "MISSING_VALUE") {
        return {
            RiskLevel::Confirm,
            false,
            true,
            {"set_property"},
            "The value to assign must be supplied explicitly and verified "
            "after the update.",
        };
    }

    if (code == "COMPONENT_DETAIL_UNAVAILABLE") {
        return {
            RiskLevel::Suggest,
            false,
            true,
            {"request_component_data"},
            "Component details are unavailable, so the target cannot be "
            "modified safely.",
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
