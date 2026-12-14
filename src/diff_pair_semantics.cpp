#include "diff_pair_semantics.hpp"

#include <algorithm>
#include <cctype>
#include <string>
#include <vector>

namespace eda_fixer {

namespace {

std::string upper_ascii(std::string value) {
    std::transform(
        value.begin(), value.end(), value.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::toupper(ch));
        });
    return value;
}

std::string token(std::string value) {
    value = upper_ascii(value);
    std::string result;
    for (unsigned char ch : value) {
        if (std::isalnum(ch)) {
            result.push_back(static_cast<char>(ch));
        }
    }
    return result;
}

bool ends_with(const std::string& value, char suffix) {
    return !value.empty() && value.back() == suffix;
}

bool contains(const std::string& value, const std::string& part) {
    return value.find(part) != std::string::npos;
}

bool plus_minus_pair(
    const std::string& a,
    const std::string& b) {
    return (ends_with(a, '+') && ends_with(b, '-')) ||
           (ends_with(a, '-') && ends_with(b, '+'));
}

DiffPairIntent make_intent(
    const std::string& inferred_intent,
    const std::string& interface_type,
    const std::string& confidence,
    std::vector<std::string> review_focus,
    std::vector<std::string> alternatives) {
    return {
        inferred_intent,
        interface_type,
        confidence,
        std::move(review_focus),
        std::move(alternatives),
    };
}

}  // namespace

DiffPairIntent infer_diff_pair_intent(
    const std::string& net_a,
    const std::string& net_b) {
    const std::string raw_a = upper_ascii(net_a);
    const std::string raw_b = upper_ascii(net_b);
    const std::string a = token(net_a);
    const std::string b = token(net_b);

    if (a == "D" && b == "D" && plus_minus_pair(raw_a, raw_b)) {
        return make_intent(
            "usb_differential_interface",
            "usb",
            "high",
            {"length_matching",
             "differential_impedance",
             "reference_plane_continuity",
             "via_and_stub_control"},
            {"generic_d_interface",
             "custom_serial_differential"});
    }

    if ((a == "DP" && b == "DM") || (a == "DM" && b == "DP") ||
        (contains(a, "USBDP") && contains(b, "USBDM")) ||
        (contains(a, "USBDM") && contains(b, "USBDP"))) {
        return make_intent(
            "usb_differential_interface",
            "usb",
            "medium",
            {"length_matching",
             "differential_impedance",
             "reference_plane_continuity",
             "via_and_stub_control"},
            {"generic_dp_dm_interface",
             "custom_high_speed_differential"});
    }

    if (contains(a, "CAN") && contains(b, "CAN") &&
        ((a.find('H') != std::string::npos &&
          b.find('L') != std::string::npos) ||
         (a.find('L') != std::string::npos &&
          b.find('H') != std::string::npos))) {
        return make_intent(
            "can_bus_differential_interface",
            "can",
            "high",
            {"length_matching",
             "termination_and_stub_length",
             "bus_topology",
             "common_mode_noise"},
            {"can_fd",
             "generic_industrial_bus"});
    }

    if (contains(a, "485") && contains(b, "485")) {
        return make_intent(
            "rs485_differential_interface",
            "rs485",
            "high",
            {"length_matching",
             "termination_and_stub_length",
             "bus_topology",
             "common_mode_noise"},
            {"rs422",
             "generic_industrial_bus"});
    }

    if (contains(a, "CLK") && contains(b, "CLK")) {
        return make_intent(
            "clock_differential_interface",
            "clock",
            "high",
            {"low_skew",
             "reference_plane_continuity",
             "crosstalk_control",
             "termination_review"},
            {"generic_differential_clock",
             "custom_clock_pair"});
    }

    if (contains(a, "LVDS") && contains(b, "LVDS")) {
        return make_intent(
            "lvds_differential_interface",
            "lvds",
            "high",
            {"length_matching",
             "differential_impedance",
             "termination_and_stub_control",
             "reference_plane_continuity"},
            {"generic_low_voltage_differential"});
    }

    const bool ethernet_like =
        contains(a, "ETH") || contains(b, "ETH") ||
        ((a == "TX" && b == "RX") ||
         (a == "RX" && b == "TX")) ||
        (plus_minus_pair(raw_a, raw_b) &&
         (contains(raw_a, "TX") || contains(raw_b, "TX") ||
          contains(raw_a, "RX") || contains(raw_b, "RX")));
    if (ethernet_like) {
        return make_intent(
            "ethernet_differential_interface",
            "ethernet",
            "medium",
            {"differential_impedance",
             "length_matching",
             "reference_plane_continuity",
             "transformer_and_termination_review"},
            {"generic_tx_rx_differential",
             "custom_high_speed_interface"});
    }

    return make_intent(
        "generic_differential_interface",
        "generic",
        "low",
        {"length_matching",
         "reference_plane_continuity",
         "route_continuity"},
        {"unknown_high_speed_interface",
         "custom_differential_protocol"});
}

}  // namespace eda_fixer
