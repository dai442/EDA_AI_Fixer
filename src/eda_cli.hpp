#pragma once

#include <cctype>
#include <cstdlib>
#include <filesystem>
#ifndef _WIN32
#include <glob.h>
#endif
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
#ifdef _WIN32
    if (home == nullptr || *home == '\0') {
        home = std::getenv("USERPROFILE");
    }
#endif
    if (home == nullptr || *home == '\0') {
        return value;
    }
    if (value == "~") {
        return home;
    }
    if (value.rfind("~/", 0) == 0) {
        return std::filesystem::path(
            std::string(home) + value.substr(1))
            .make_preferred()
            .string();
    }
#ifdef _WIN32
    if (value.rfind("~\\", 0) == 0) {
        return std::filesystem::path(
            std::string(home) + value.substr(1))
            .make_preferred()
            .string();
    }
#endif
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
#ifdef _WIN32
    constexpr char delimiter = ';';
#else
    constexpr char delimiter = ':';
#endif

    std::vector<std::string> candidate_names = {name};
#ifdef _WIN32
    std::string lower_name = name;
    for (char& ch : lower_name) {
        ch = static_cast<char>(
            std::tolower(static_cast<unsigned char>(ch)));
    }
    if (lower_name.size() < 4 ||
        lower_name.substr(lower_name.size() - 4) != ".exe") {
        candidate_names.push_back(name + ".exe");
    }
#endif

    std::size_t start = 0;
    while (start <= path.size()) {
        const std::size_t separator = path.find(delimiter, start);
        std::string directory =
            separator == std::string::npos
                ? path.substr(start)
                : path.substr(start, separator - start);

#ifdef _WIN32
        if (directory.size() >= 2 &&
            directory.front() == '"' &&
            directory.back() == '"') {
            directory = directory.substr(1, directory.size() - 2);
        }
#endif

        const std::string base_directory =
            directory.empty() ? std::string(".") : directory;

        for (const std::string& candidate_name : candidate_names) {
            const std::filesystem::path candidate =
                std::filesystem::path(base_directory) / candidate_name;
            if (regular_file_exists(candidate)) {
                return candidate.string();
            }
        }

        if (separator == std::string::npos) {
            break;
        }
        start = separator + 1;
    }
    return {};
}

#ifndef _WIN32
inline void append_glob_matches(
    const std::string& pattern,
    std::vector<std::string>& candidates) {
    glob_t matches{};
    const int status =
        ::glob(pattern.c_str(), 0, nullptr, &matches);
    if (status == 0) {
        for (std::size_t index = 0;
             index < matches.gl_pathc;
             ++index) {
            candidates.emplace_back(matches.gl_pathv[index]);
        }
    }
    if (status == 0 || matches.gl_pathv != nullptr) {
        globfree(&matches);
    }
}
#endif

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

#ifdef _WIN32
    for (const std::string& name : executable_names) {
        const std::string resolved = detail::find_on_path(name);
        if (!resolved.empty()) {
            return resolved;
        }
    }
#else
    for (const std::string& name : executable_names) {
        const std::string resolved = detail::find_on_path(name);
        if (!resolved.empty()) {
            return resolved;
        }
    }
#endif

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

#ifdef _WIN32
    std::vector<std::filesystem::path> program_roots;

    const char* program_files = std::getenv("ProgramFiles");
    if (program_files != nullptr && *program_files != '\0') {
        program_roots.emplace_back(program_files);
    }

    const char* program_files_x86 = std::getenv("ProgramFiles(x86)");
    if (program_files_x86 != nullptr && *program_files_x86 != '\0') {
        program_roots.emplace_back(program_files_x86);
    }

    for (char drive = 'C'; drive <= 'Z'; ++drive) {
        const std::string drive_root =
            std::string(1, drive) + ":/";
        std::error_code drive_error;
        if (!std::filesystem::exists(drive_root, drive_error) ||
            drive_error) {
            continue;
        }
        program_roots.emplace_back(
            std::filesystem::path(drive_root) / "Program Files");
        program_roots.emplace_back(
            std::filesystem::path(drive_root) / "Program Files (x86)");
    }

    for (const auto& root : program_roots) {
        for (const std::string& product :
             {"lceda-pro", "easyeda-pro"}) {
            for (const std::string& executable :
                 {"lceda-pro.exe", "easyeda-pro.exe"}) {
                const std::filesystem::path candidate =
                    root / product / executable;
                if (detail::regular_file_exists(candidate)) {
                    return candidate.string();
                }
            }
        }
    }

    return "lceda-pro.exe";
#else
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
#endif
}

}  // namespace eda_fixer
