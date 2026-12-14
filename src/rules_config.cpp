#include "rules_config.hpp"

#include <fstream>
#include <stdexcept>

namespace eda_fixer {

namespace {

std::string string_value(const nlohmann::json& value,
                         const char* key,
                         const std::string& fallback = {}) {
    if (value.is_object() && value.contains(key) &&
        value[key].is_string()) {
        return value[key].get<std::string>();
    }
    return fallback;
}

std::string issue_string(const nlohmann::json& issue,
                         const char* key) {
    const std::string value = string_value(issue, key);
    if (!value.empty()) {
        return value;
    }
    if (issue.contains("evidence") && issue["evidence"].is_object()) {
        return string_value(issue["evidence"], key);
    }
    if (std::string(key) == "net") {
        return string_value(issue, "powerNet");
    }
    if (std::string(key) == "primitiveId" &&
        issue.contains("primitiveIds") &&
        issue["primitiveIds"].is_array() &&
        !issue["primitiveIds"].empty() &&
        issue["primitiveIds"][0].is_string()) {
        return issue["primitiveIds"][0].get<std::string>();
    }
    return {};
}

bool matches_string(const nlohmann::json& issue,
                    const nlohmann::json& rule,
                    const char* key) {
    if (!rule.contains(key)) {
        return true;
    }
    if (!rule[key].is_string()) {
        return false;
    }
    const std::string expected = rule[key].get<std::string>();
    return expected.empty() || issue_string(issue, key) == expected;
}

}  // namespace

nlohmann::json load_rules_config(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return nlohmann::json::object();
    }
    nlohmann::json document;
    input >> document;
    if (!document.is_object()) {
        throw std::runtime_error("rules config must be an object");
    }
    if (document.contains("ignore") &&
        !document["ignore"].is_array()) {
        throw std::runtime_error("rules config ignore must be an array");
    }
    return document;
}

bool issue_matches_ignore(const nlohmann::json& issue,
                          const nlohmann::json& rule) {
    if (!rule.is_object()) {
        return false;
    }
    for (const char* key :
         {"code", "designator", "net", "source", "pcbName",
          "padId", "primitiveId"}) {
        if (!matches_string(issue, rule, key)) {
            return false;
        }
    }
    return true;
}

std::vector<nlohmann::json> filter_ignored_issues(
    const std::vector<nlohmann::json>& issues,
    const nlohmann::json& config,
    nlohmann::json& ignored) {
    std::vector<nlohmann::json> kept;
    const nlohmann::json rules =
        config.value("ignore", nlohmann::json::array());
    for (const auto& issue : issues) {
        const nlohmann::json* matched = nullptr;
        for (const auto& rule : rules) {
            if (issue_matches_ignore(issue, rule)) {
                matched = &rule;
                break;
            }
        }
        if (matched == nullptr) {
            kept.push_back(issue);
            continue;
        }
        ignored.push_back({
            {"code", issue.value("code", std::string{})},
            {"reason", matched->value("reason", std::string{
                           "已按项目规则忽略"})},
            {"designator", issue.value("designator", std::string{})},
            {"net", issue_string(issue, "net")},
            {"source", issue.value("source", std::string{})},
        });
    }
    return kept;
}

}  // namespace eda_fixer
