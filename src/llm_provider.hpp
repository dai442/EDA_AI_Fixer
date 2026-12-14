#pragma once

#include <string>
#include <vector>

#include "json.hpp"

namespace eda_fixer {

struct LlmModelConfig {
    std::string name;
    std::string base_url;
    std::string model;
    std::string api_key_env;
    std::string api_key_override;
};

struct LlmResult {
    bool ok = false;
    int status = -1;
    long long duration_ms = 0;
    nlohmann::json body;
    std::string raw;
    std::string error;
};

std::vector<LlmModelConfig> load_llm_models();
LlmModelConfig find_llm_model(
    const std::vector<LlmModelConfig>& models,
    const std::string& name);
LlmResult post_chat_completion(
    const LlmModelConfig& model,
    const nlohmann::json& request_body);

}  // namespace eda_fixer
