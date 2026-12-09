#include "approval.hpp"

#include <openssl/evp.h>

#include <chrono>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>

namespace fs = std::filesystem;

namespace eda_fixer {

std::string sha256_bytes(const std::string& value) {
    EVP_MD_CTX* context = EVP_MD_CTX_new();
    if (context == nullptr) {
        throw std::runtime_error("EVP_MD_CTX_new failed");
    }
    if (EVP_DigestInit_ex(context, EVP_sha256(), nullptr) != 1 ||
        EVP_DigestUpdate(context, value.data(), value.size()) != 1) {
        EVP_MD_CTX_free(context);
        throw std::runtime_error("SHA-256 update failed");
    }

    unsigned char digest[EVP_MAX_MD_SIZE]{};
    unsigned int size = 0;
    if (EVP_DigestFinal_ex(context, digest, &size) != 1) {
        EVP_MD_CTX_free(context);
        throw std::runtime_error("SHA-256 finalization failed");
    }
    EVP_MD_CTX_free(context);

    std::ostringstream output;
    output << std::hex << std::setfill('0');
    for (unsigned int i = 0; i < size; ++i) {
        output << std::setw(2) << static_cast<unsigned int>(digest[i]);
    }
    return output.str();
}

std::string sha256_file(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open " + path);
    }

    EVP_MD_CTX* context = EVP_MD_CTX_new();
    if (context == nullptr) {
        throw std::runtime_error("EVP_MD_CTX_new failed");
    }
    if (EVP_DigestInit_ex(context, EVP_sha256(), nullptr) != 1) {
        EVP_MD_CTX_free(context);
        throw std::runtime_error("SHA-256 initialization failed");
    }

    char buffer[64 * 1024];
    while (input) {
        input.read(buffer, sizeof(buffer));
        const std::streamsize count = input.gcount();
        if (count > 0 &&
            EVP_DigestUpdate(context, buffer,
                             static_cast<std::size_t>(count)) != 1) {
            EVP_MD_CTX_free(context);
            throw std::runtime_error("SHA-256 update failed");
        }
    }

    unsigned char digest[EVP_MAX_MD_SIZE]{};
    unsigned int size = 0;
    if (EVP_DigestFinal_ex(context, digest, &size) != 1) {
        EVP_MD_CTX_free(context);
        throw std::runtime_error("SHA-256 finalization failed");
    }
    EVP_MD_CTX_free(context);

    std::ostringstream output;
    output << std::hex << std::setfill('0');
    for (unsigned int i = 0; i < size; ++i) {
        output << std::setw(2) << static_cast<unsigned int>(digest[i]);
    }
    return output.str();
}

std::string canonical_plan_hash(const nlohmann::json& plan) {
    nlohmann::json canonical = plan;
    if (canonical.contains("actions") && canonical["actions"].is_array()) {
        for (auto& action : canonical["actions"]) {
            action.erase("approval");
            action.erase("selectedAction");
            action.erase("status");
        }
    }
    return sha256_bytes(canonical.dump());
}

std::string snapshot_manifest_hash(const std::string& snapshot_root) {
    const fs::path manifest =
        fs::path(snapshot_root) / ".eda_fixer_snapshot.json";
    if (!fs::is_regular_file(manifest)) {
        throw std::runtime_error("snapshot manifest is missing");
    }
    return sha256_file(manifest.string());
}

bool validate_approval(const nlohmann::json& action,
                       const nlohmann::json& plan,
                       const std::string& snapshot_root,
                       std::string& error) {
    if (!action.contains("approval") ||
        !action["approval"].is_object()) {
        error = "approval record is missing";
        return false;
    }

    const auto& approval = action["approval"];
    if (!approval.value("approved", false)) {
        error = "approval is not active";
        return false;
    }
    if (approval.value("action", std::string{}) !=
        action.value("selectedAction", std::string{})) {
        error = "approval action does not match selected action";
        return false;
    }
    if (approval.value("issueFingerprint", std::string{}) !=
        action.value("fingerprint", std::string{})) {
        error = "approval target fingerprint is stale";
        return false;
    }

    try {
        if (approval.value("planHash", std::string{}) !=
            canonical_plan_hash(plan)) {
            error = "approved plan has changed";
            return false;
        }
        if (approval.value("snapshotHash", std::string{}) !=
            snapshot_manifest_hash(snapshot_root)) {
            error = "approval snapshot is stale";
            return false;
        }
    } catch (const std::exception& exception) {
        error = exception.what();
        return false;
    }

    const auto now = std::chrono::duration_cast<std::chrono::seconds>(
                         std::chrono::system_clock::now().time_since_epoch())
                         .count();
    if (!approval.contains("expiresAtUnix") ||
        !approval["expiresAtUnix"].is_number_integer() ||
        approval["expiresAtUnix"].get<long long>() <= now) {
        error = "approval has expired";
        return false;
    }

    return true;
}

}  // namespace eda_fixer
