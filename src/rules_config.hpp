#pragma once

#include <string>
#include <vector>

#include "json.hpp"

namespace eda_fixer {

nlohmann::json load_rules_config(const std::string& path);
bool issue_matches_ignore(const nlohmann::json& issue,
                          const nlohmann::json& rule);
std::vector<nlohmann::json> filter_ignored_issues(
    const std::vector<nlohmann::json>& issues,
    const nlohmann::json& config,
    nlohmann::json& ignored);

}  // namespace eda_fixer
