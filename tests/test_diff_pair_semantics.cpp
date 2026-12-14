#include <iostream>
#include <string>

#include "diff_pair_semantics.hpp"

using eda_fixer::infer_diff_pair_intent;

void expect(
    const std::string& a,
    const std::string& b,
    const std::string& intent,
    const std::string& type,
    const std::string& confidence) {
    const auto result = infer_diff_pair_intent(a, b);
    if (result.inferred_intent != intent ||
        result.interface_type != type ||
        result.confidence != confidence) {
        std::cerr << "unexpected inference for " << a << "/" << b
                  << ": " << result.inferred_intent << ", "
                  << result.interface_type << ", "
                  << result.confidence << "\n";
        std::exit(1);
    }
}

int main() {
    expect("D+", "D-", "usb_differential_interface", "usb", "high");
    expect("DP", "DM", "usb_differential_interface", "usb", "medium");
    expect("CAN_H", "CAN_L", "can_bus_differential_interface", "can", "high");
    expect("RS485_A", "RS485_B", "rs485_differential_interface", "rs485", "high");
    expect("CLK+", "CLK-", "clock_differential_interface", "clock", "high");
    expect("LVDS+", "LVDS-", "lvds_differential_interface", "lvds", "high");
    expect("ETH_TX+", "ETH_TX-", "ethernet_differential_interface", "ethernet", "medium");
    expect("FOO+", "FOO-", "generic_differential_interface", "generic", "low");
    expect("CAN_L", "CAN_H", "can_bus_differential_interface", "can", "high");

    std::cout << "diff pair semantics tests passed\n";
    return 0;
}
