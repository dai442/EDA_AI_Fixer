#include "llm_provider.hpp"

#include <chrono>
#include <cstdlib>
#include <fstream>
#include <stdexcept>

#include "httplib.h"

namespace eda_fixer {

namespace {

std::string env_value(const char* key, const char* fallback = "") {
    const char* value = std::getenv(key);
    return value == nullptr || *value == '\0' ? fallback : value;
}

LlmModelConfig default_model() {
    LlmModelConfig model;
    model.name = env_value("EDA_LLM_NAME", "deepseek");
    model.base_url = env_value(
        "EDA_LLM_BASE_URL", "https://api.deepseek.com");
    model.model = env_value("EDA_LLM_MODEL", "deepseek-flash");
    model.api_key_env = env_value(
        "EDA_LLM_API_KEY_ENV", "DEEPSEEK_API_KEY");
    model.api_key_override = env_value("EDA_LLM_API_KEY");
    return model;
}

}  // namespace

std::vector<LlmModelConfig> load_llm_models() {
    std::vector<LlmModelConfig> models;
    const std::string path = env_value("EDA_MODELS_FILE", "models.json");
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        models.push_back(default_model());
        return models;
    }

    nlohmann::json document;
    input >> document;
    if (!document.contains("models") || !document["models"].is_array()) {
        throw std::runtime_error("models.json has no models array");
    }

    for (const auto& item : document["models"]) {
        if (!item.is_object()) {
            continue;
        }
        LlmModelConfig model;
        model.name = item.value("name", std::string{});
        model.base_url = item.value("baseUrl", std::string{});
        model.model = item.value("model", std::string{});
        model.api_key_env = item.value("apiKeyEnv", std::string{});
        if (model.name.empty() || model.base_url.empty() ||
            model.model.empty() || model.api_key_env.empty()) {
            throw std::runtime_error(
                "each model requires name, baseUrl, model, apiKeyEnv");
        }
        models.push_back(model);
    }

    if (models.empty()) {
        models.push_back(default_model());
    }
    return models;
}

LlmModelConfig find_llm_model(
    const std::vector<LlmModelConfig>& models,
    const std::string& name) {
    for (const auto& model : models) {
        if (name.empty() || model.name == name) {
            return model;
        }
    }
    throw std::runtime_error("unknown model: " + name);
}

LlmResult post_chat_completion(
    const LlmModelConfig& model,
    const nlohmann::json& request_body) {
    LlmResult result;
    std::string api_key = model.api_key_override;
    if (api_key.empty()) {
        api_key = env_value(model.api_key_env.c_str());
    }
    if (api_key.empty()) {
        result.error =
            "API key environment is not set: " + model.api_key_env;
        return result;
    }

    httplib::Client client(model.base_url);
    client.set_connection_timeout(20, 0);
    client.set_read_timeout(90, 0);
    client.set_write_timeout(90, 0);

    const auto started = std::chrono::steady_clock::now();
    const auto response = client.Post(
        "/chat/completions",
        httplib::Headers{
            {"Authorization", "Bearer " + api_key},
        },
        request_body.dump(),
        "application/json");
    result.duration_ms =
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - started)
            .count();

    if (!response) {
        result.error = "HTTP request failed";
        return result;
    }

    result.status = response->status;
    result.raw = response->body;
    if (response->status != 200) {
        result.error =
            "HTTP status " + std::to_string(response->status);
        return result;
    }

    try {
        result.body = nlohmann::json::parse(response->body);
    } catch (const std::exception& error) {
        result.error =
            std::string("response JSON parse failed: ") + error.what();
        return result;
    }
    result.ok = true;
    return result;
}

}  // namespace eda_fixer
