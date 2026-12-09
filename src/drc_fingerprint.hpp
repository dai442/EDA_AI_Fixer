#pragma once

#include <algorithm>
#include <sstream>
#include <string>
#include <vector>

#include "json.hpp"

namespace eda_fixer {

inline std::vector<std::string> sorted_unique(
    std::vector<std::string> values) {
    std::sort(values.begin(), values.end());
    values.erase(std::unique(values.begin(), values.end()), values.end());
    return values;
}

inline std::string join_values(const std::vector<std::string>& values) {
    std::ostringstream output;
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i != 0) {
            output << ',';
        }
        output << values[i];
    }
    return output.str();
}

inline std::string drc_fingerprint(const nlohmann::json& item) {
    std::vector<std::string> primitive_ids;
    std::vector<std::string> sheets;

    if (item.contains("primitives") && item["primitives"].is_array()) {
        for (const auto& primitive : item["primitives"]) {
            const std::string id =
                primitive.value("primitiveId", std::string{});
            if (!id.empty()) {
                primitive_ids.push_back(id);
            }
            const std::string sheet =
                primitive.value("sheet", std::string{});
            if (!sheet.empty()) {
                sheets.push_back(sheet);
            }
        }
    }

    std::ostringstream output;
    output << "rule=" << item.value("rule", std::string("UNKNOWN"))
           << "|sheets=" << join_values(sorted_unique(sheets))
           << "|primitives=" << join_values(sorted_unique(primitive_ids))
           << "|net=" << item.value("net", std::string{});
    return output.str();
}

}  // namespace eda_fixer
