#include <iostream>

#include "device_semantics.hpp"
#include "json.hpp"

using json = nlohmann::json;

int main() {
    const json semantics = {
        {"devices", json::array({
            {
                {"match", json::array({"74HC138"})},
                {"pins", {
                    {"A0", "input"},
                    {"Y0", "output"},
                    {"1", "input"},
                }},
                {"powerSource", false},
            },
            {
                {"match", json::array({"SC8815"})},
                {"pins", {{"24", "power"}}},
                {"powerSource", true},
            },
        })},
    };

    if (eda_fixer::lookup_device_pin_type(
            semantics, "74HC138N", "1", "A0") != "input" ||
        eda_fixer::lookup_device_pin_type(
            semantics, "74HC138N", "99", "Y0") != "output" ||
        eda_fixer::lookup_device_pin_type(
            semantics, "SC8815QDER", "24", "") != "power") {
        std::cerr << "pin semantics mismatch\n";
        return 1;
    }
    if (!eda_fixer::lookup_device_power_source(
            semantics, "SC8815QDER") ||
        eda_fixer::lookup_device_power_source(
            semantics, "74HC138N")) {
        std::cerr << "power source mismatch\n";
        return 1;
    }
    std::cout << "device semantics tests passed\n";
    return 0;
}
