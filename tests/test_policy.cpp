#include <iostream>
#include <string>

#include "policy.hpp"

int main() {
    struct Case {
        const char* code;
        eda_fixer::RiskLevel level;
        bool auto_repairable;
        bool requires_approval;
    };

    const Case cases[] = {
        {"MULTIPLE_OUTPUT_DRIVERS", eda_fixer::RiskLevel::Refuse, false, true},
        {"POWER_NET_UNSOURCED", eda_fixer::RiskLevel::Suggest, false, true},
        {"PIN_NO_NET_NO_NC", eda_fixer::RiskLevel::Confirm, false, true},
        {"PULL_DIRECTION_CONFLICT", eda_fixer::RiskLevel::Suggest, false, true},
        {"HIGH_LOW_VOLTAGE_CLEARANCE", eda_fixer::RiskLevel::Refuse, false, true},
        {"VIA_CLEARANCE_CONFLICT", eda_fixer::RiskLevel::Refuse, false, true},
        {"VIA_PLANE_CLEARANCE_CONFLICT", eda_fixer::RiskLevel::Refuse, false, true},
        {"COPPER_BOARD_EDGE_CLEARANCE", eda_fixer::RiskLevel::Suggest, false, true},
        {"MISSING_NEARBY_DECOUPLING", eda_fixer::RiskLevel::Suggest, false, true},
        {"DFM_VIA_IN_PAD", eda_fixer::RiskLevel::Suggest, false, true},
        {"DFM_THIN_TRACE", eda_fixer::RiskLevel::Suggest, false, true},
        {"POWER_TRACE_TOO_NARROW", eda_fixer::RiskLevel::Suggest, false, true},
        {"PCB_DECOUPLING_TOO_FAR", eda_fixer::RiskLevel::Suggest, false, true},
        {"DFM_BLIND_VIA", eda_fixer::RiskLevel::Suggest, false, true},
        {"PCB_ORPHAN_COMPONENT", eda_fixer::RiskLevel::Suggest, false, true},
    };

    for (const Case& item : cases) {
        const auto decision = eda_fixer::classify_issue(item.code);
        if (decision.level != item.level ||
            decision.auto_repairable != item.auto_repairable ||
            decision.requires_human_approval != item.requires_approval) {
            std::cerr << "Policy mismatch: " << item.code << '\n';
            return 1;
        }
    }

    std::cout << "policy tests passed\n";
    return 0;
}
