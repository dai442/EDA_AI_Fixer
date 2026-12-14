#pragma once

#include <string>
#include <vector>

#include "json.hpp"

namespace eda_fixer {

struct CliResponse {
    bool ok = false;
    int exit_code = -1;
    nlohmann::json body;
    std::string raw;
    std::string error;
};

class EdaCli {
public:
    EdaCli(std::string executable, std::string session_id);

    CliResponse execute(
        const std::vector<std::string>& arguments) const;
    CliResponse invoke(const std::string& code) const;
    CliResponse validate(const std::string& windows_file) const;

private:
    CliResponse run(
        const std::vector<std::string>& arguments,
        const std::string& mode,
        const std::string& code) const;

    std::string executable_;
    std::string session_id_;
};

std::string shell_quote(const std::string& value);
std::string to_windows_path(const std::string& path);

}  // namespace eda_fixer
