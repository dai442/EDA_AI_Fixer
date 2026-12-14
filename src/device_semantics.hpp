#pragma once

#include <string>

#include "json.hpp"

namespace eda_fixer {

nlohmann::json load_device_semantics(const std::string& path);
std::string lookup_device_pin_type(
    const nlohmann::json& semantics,
    const std::string& component_name,
    const std::string& pin_number,
    const std::string& pin_name);
bool lookup_device_power_source(
    const nlohmann::json& semantics,
    const std::string& component_name);

}  // namespace eda_fixer
