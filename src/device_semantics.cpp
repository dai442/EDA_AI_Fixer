#include "device_semantics.hpp"

#include <algorithm>
#include <cctype>
#include <fstream>
#include <stdexcept>

namespace eda_fixer {

namespace {

std::string lower(std::string value) {
    std::transform(
        value.begin(), value.end(), value.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
    return value;
}

const nlohmann::json* matching_device(
    const nlohmann::json& semantics,
    const std::string& component_name) {
    if (!semantics.is_object() || !semantics.contains("devices") ||
        !semantics["devices"].is_array()) {
        return nullptr;
    }
    const std::string name = lower(component_name);
    for (const auto& device : semantics["devices"]) {
        if (!device.is_object() || !device.contains("match") ||
            !device["match"].is_array()) {
            continue;
        }
        for (const auto& pattern : device["match"]) {
            if (!pattern.is_string()) {
                continue;
            }
            const std::string normalized =
                lower(pattern.get<std::string>());
            if (!normalized.empty() &&
                name.find(normalized) != std::string::npos) {
                return &device;
            }
        }
    }
    return nullptr;
}

}  // namespace

nlohmann::json load_device_semantics(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return nlohmann::json::object();
    }
    nlohmann::json document;
    input >> document;
    if (!document.is_object() || !document.contains("devices") ||
        !document["devices"].is_array()) {
        throw std::runtime_error(
            "device semantics must contain a devices array");
    }
    return document;
}

std::string lookup_device_pin_type(
    const nlohmann::json& semantics,
    const std::string& component_name,
    const std::string& pin_number,
    const std::string& pin_name) {
    const nlohmann::json* device =
        matching_device(semantics, component_name);
    if (device == nullptr || !device->contains("pins") ||
        !(*device)["pins"].is_object()) {
        return {};
    }
    const nlohmann::json& pins = (*device)["pins"];
    for (const std::string& key : {pin_number, pin_name}) {
        if (key.empty() || !pins.contains(key) ||
            !pins[key].is_string()) {
            continue;
        }
        return lower(pins[key].get<std::string>());
    }
    return {};
}

bool lookup_device_power_source(
    const nlohmann::json& semantics,
    const std::string& component_name) {
    const nlohmann::json* device =
        matching_device(semantics, component_name);
    return device != nullptr &&
           device->value("powerSource", false);
}

}  // namespace eda_fixer
