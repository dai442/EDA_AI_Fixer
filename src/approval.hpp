#pragma once

#include <string>

#include "json.hpp"

namespace eda_fixer {

std::string sha256_bytes(const std::string& value);
std::string sha256_file(const std::string& path);
std::string canonical_plan_hash(const nlohmann::json& plan);
std::string snapshot_manifest_hash(const std::string& snapshot_root);

bool validate_approval(const nlohmann::json& action,
                       const nlohmann::json& plan,
                       const std::string& snapshot_root,
                       std::string& error);

}  // namespace eda_fixer
