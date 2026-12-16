#include <iostream>
#include <stdexcept>
#include <vector>

#include "json.hpp"
#include "rules_config.hpp"

using json = nlohmann::json;

int main() {
    const json config = {
        {"ignore", json::array({
            {
                {"code", "PIN_NO_NET_NO_NC"},
                {"designator", "U4"},
                {"reason", "保留调试引脚"},
            },
            {
                {"code", "DFM_VIA_IN_PAD"},
                {"net", "GND"},
                {"reason", "散热过孔"},
            },
        })},
    };

    std::vector<json> issues = {
        {{"code", "PIN_NO_NET_NO_NC"}, {"designator", "U4"}, {"source", "netlist"}},
        {{"code", "PIN_NO_NET_NO_NC"}, {"designator", "U5"}, {"source", "netlist"}},
        {{"code", "DFM_VIA_IN_PAD"}, {"source", "pcb-dfm"},
         {"evidence", {{"net", "GND"}}}},
    };
    json ignored = json::array();
    const auto kept = eda_fixer::filter_ignored_issues(
        issues, config, ignored);

    if (kept.size() != 1 || ignored.size() != 2) {
        std::cerr << "unexpected filter counts\n";
        return 1;
    }
    if (kept[0]["designator"] != "U5") {
        std::cerr << "wrong issue kept\n";
        return 1;
    }
    bool rejected = false;
    try {
        eda_fixer::validate_rules_config({
            {"unknownRule", true},
        });
    } catch (const std::runtime_error&) {
        rejected = true;
    }
    if (!rejected) {
        std::cerr << "unknown top-level rule key was accepted\n";
        return 1;
    }
    rejected = false;
    try {
        eda_fixer::validate_rules_config({
            {"ignore", json::array({
                {{"code", "X"}, {"typo", "Y"}},
            })},
        });
    } catch (const std::runtime_error&) {
        rejected = true;
    }
    if (!rejected) {
        std::cerr << "unknown ignore rule key was accepted\n";
        return 1;
    }
    std::cout << "rules config tests passed\n";
    return 0;
}
