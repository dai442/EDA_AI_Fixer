#include "eda_api.hpp"

#include <array>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <iostream>
#include <poll.h>
#include <sstream>
#include <unistd.h>
#include <utility>

namespace eda_fixer {

std::string shell_quote(const std::string& value) {
    std::string result = "'";
    for (char ch : value) {
        if (ch == '\'') {
            result += "'\\''";
        } else {
            result += ch;
        }
    }
    result += "'";
    return result;
}

EdaCli::EdaCli(std::string executable, std::string session_id)
    : executable_(std::move(executable)),
      session_id_(std::move(session_id)) {}

CliResponse EdaCli::execute(const std::string& arguments) const {
    return run(arguments);
}

CliResponse EdaCli::invoke(const std::string& code) const {
    std::ostringstream args;
    args << "invoke --session " << shell_quote(session_id_)
         << " --code " << shell_quote(code);
    return run(args.str());
}

CliResponse EdaCli::validate(const std::string& windows_file) const {
    std::ostringstream args;
    args << "format validate --file " << shell_quote(windows_file);
    return run(args.str());
}

CliResponse EdaCli::run(const std::string& arguments) const {
    CliResponse response;

    const std::string command =
        "timeout -k 5s 120s " + shell_quote(executable_) + " " + arguments +
        " 2>&1";

    FILE* pipe = popen(command.c_str(), "r");
    if (pipe == nullptr) {
        response.error = "popen failed";
        return response;
    }

    const int descriptor = fileno(pipe);
    const auto started = std::chrono::steady_clock::now();
    auto last_heartbeat = started;
    bool finished = false;
    while (!finished) {
        pollfd item{};
        item.fd = descriptor;
        item.events = POLLIN | POLLHUP;
        const int ready = poll(&item, 1, 1000);
        if (ready < 0) {
            if (errno == EINTR) {
                continue;
            }
            break;
        }
        if (ready == 0) {
            const auto now = std::chrono::steady_clock::now();
            if (now - last_heartbeat >= std::chrono::seconds(5)) {
                const auto elapsed =
                    std::chrono::duration_cast<std::chrono::seconds>(
                        now - started)
                        .count();
                std::cerr << "[eda] waiting for CLI response ("
                          << elapsed << "s)\n";
                last_heartbeat = now;
            }
            continue;
        }

        std::array<char, 4096> buffer{};
        const ssize_t count =
            read(descriptor, buffer.data(), buffer.size());
        if (count > 0) {
            response.raw.append(buffer.data(),
                                static_cast<std::size_t>(count));
        } else if (count == 0) {
            finished = true;
        } else if (errno != EAGAIN && errno != EWOULDBLOCK &&
                   errno != EINTR) {
            break;
        }
    }

    const int status = pclose(pipe);
    response.exit_code = status;

    const std::size_t json_start = response.raw.find("{\"ok\":");
    const std::size_t json_end = response.raw.rfind('}');

    if (json_start == std::string::npos || json_end == std::string::npos ||
        json_end < json_start) {
        response.error = "EDA CLI did not return JSON";
        return response;
    }

    try {
        response.body = nlohmann::json::parse(
            response.raw.substr(json_start, json_end - json_start + 1));
        response.ok = response.body.value("ok", false);
    } catch (const std::exception& error) {
        response.error = std::string("JSON parse failed: ") + error.what();
    }

    return response;
}

}  // namespace eda_fixer
