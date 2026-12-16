#pragma once

#include <cerrno>
#include <cstdlib>
#include <string>

namespace eda_fixer {

inline int subprocess_timeout_seconds(int fallback = 900) {
    const char* raw = std::getenv(
        "EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS");
    if (raw == nullptr || *raw == '\0') {
        return fallback;
    }
    char* end = nullptr;
    errno = 0;
    const long parsed = std::strtol(raw, &end, 10);
    if (errno != 0 || end == raw || *end != '\0' ||
        parsed <= 0 || parsed > 86400) {
        return fallback;
    }
    return static_cast<int>(parsed);
}

inline std::string timeout_prefix(int seconds,
                                  int kill_after_seconds = 10) {
    if (seconds <= 0) {
        return {};
    }
    if (kill_after_seconds <= 0) {
        kill_after_seconds = 10;
    }
    return "timeout -k " +
           std::to_string(kill_after_seconds) + "s " +
           std::to_string(seconds) + "s ";
}

}  // namespace eda_fixer
