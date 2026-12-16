#pragma once

#include <cstdlib>
#include <filesystem>
#include <glob.h>
#include <string>
#include <vector>

namespace eda_fixer {
namespace detail {

inline std::string trim_cli_value(std::string value) {
    const std::size_t first = value.find_first_not_of(" \t\r\n");
    if (first == std::string::npos) {
        return {};
    }
    const std::size_t last = value.find_last_not_of(" \t\r\n");
    return value.substr(first, last - first + 1);
}

inline std::string expand_home(std::string value) {
    const char* home = std::getenv("HOME");
    if (home == nullptr || *home == '\0') {
        return value;
    }
    if (value == "~") {
        return home;
    }
    if (value.rfind("~/", 0) == 0) {
        return std::string(home) + value.substr(1);
    }
    return value;
}

inline bool regular_file_exists(const std::filesystem::path& path) {
    std::error_code error;
    return std::filesystem::is_regular_file(path, error);
}

inline bool has_path_separator(const std::string& value) {
    return value.find('/') != std::string::npos ||
           value.find('\\') != std::string::npos;
}

inline std::string find_on_path(const std::string& name) {
    const char* raw_path = std::getenv("PATH");
    if (raw_path == nullptr || *raw_path == '\0') {
        return {};
    }
    const std::string path = raw_path;
    std::size_t start = 0;
    while (start <= path.size()) {
        const std::size_t separator = path.find(':', start);
        const std::string directory =
            separator == std::string::npos
                ? path.substr(start)
                : path.substr(start, separator - start);
        const std::string base_directory =
            directory.empty() ? std::string(".") : directory;
        const std::filesystem::path candidate =
            std::filesystem::path(base_directory) / name;
        if (regular_file_exists(candidate)) {
            return candidate.string();
        }
        if (separator == std::string::npos) {
            break;
        }
        start = separator + 1;
    }
    return {};
}

inline void append_glob_matches(
    const std::string& pattern,
    std::vector<std::string>& candidates) {
    glob_t matches{};
    const int status =
        ::glob(pattern.c_str(), 0, nullptr, &matches);
    if (status == 0) {
        for (std::size_t index = 0;
             index < matches.gl_pathc; ++index) {
            candidates.emplace_back(matches.gl_pathv[index]);
        }
    }
    if (status == 0 || matches.gl_pathv != nullptr) {
        globfree(&matches);
    }
}

}  // namespace detail

inline std::string default_eda_cli() {
    if (const char* raw = std::getenv("EDA_CLI")) {
        const std::string explicit_value =
            detail::trim_cli_value(raw);
        if (!explicit_value.empty()) {
            if (!detail::has_path_separator(explicit_value)) {
                const std::string resolved =
                    detail::find_on_path(explicit_value);
                if (!resolved.empty()) {
                    return resolved;
                }
            }
            return detail::expand_home(explicit_value);
        }
    }

    const std::vector<std::string> executable_names = {
        "lceda-pro",
        "easyeda-pro",
        "lceda-pro.exe",
        "easyeda-pro.exe",
    };
    for (const std::string& name : executable_names) {
        const std::string resolved = detail::find_on_path(name);
        if (!resolved.empty()) {
            return resolved;
        }
    }

    if (const char* raw_local_app_data =
            std::getenv("LOCALAPPDATA")) {
        const std::string local_app_data =
            detail::trim_cli_value(raw_local_app_data);
        if (!local_app_data.empty()) {
            for (const std::string& product :
                 {"lceda-pro", "easyeda-pro"}) {
                for (const std::string& executable :
                     {"lceda-pro.exe", "easyeda-pro.exe"}) {
                    const std::filesystem::path candidate =
                        std::filesystem::path(local_app_data) /
                        "Programs" / product / executable;
                    if (detail::regular_file_exists(candidate)) {
                        return candidate.string();
                    }
                }
            }
        }
    }

    const std::vector<std::string> patterns = {
        "/mnt/[a-z]/Users/*/AppData/Local/Programs/"
        "lceda-pro/lceda-pro.exe",
        "/mnt/[a-z]/Users/*/AppData/Local/Programs/"
        "easyeda-pro/easyeda-pro.exe",
        "/mnt/[a-z]/Program Files/"
        "lceda-pro/lceda-pro.exe",
        "/mnt/[a-z]/Program Files/"
        "easyeda-pro/easyeda-pro.exe",
        "/mnt/[a-z]/Program Files (x86)/"
        "lceda-pro/lceda-pro.exe",
        "/mnt/[a-z]/Program Files (x86)/"
        "easyeda-pro/easyeda-pro.exe",
    };
    std::vector<std::string> candidates;
    for (const std::string& pattern : patterns) {
        detail::append_glob_matches(pattern, candidates);
    }
    for (const std::string& candidate : candidates) {
        if (detail::regular_file_exists(candidate)) {
            return candidate;
        }
    }
    return "lceda-pro";
}

}  // namespace eda_fixer
