#pragma once

#include <string>
#include <vector>

#include "json.hpp"

namespace eda_fixer {

std::vector<std::string> allowed_decision_actions(
    const std::string& issue_code);
nlohmann::json validate_llm_decision(
    const nlohmann::json& issue,
    const nlohmann::json& decision);

}  // namespace eda_fixer
