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

#include "process_timeout.hpp"

namespace eda_fixer {

using json = nlohmann::json;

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

std::string to_windows_path(const std::string& path) {
    if (path.empty() || path.front() != '/') {
        return path;
    }
    FILE* pipe = popen(
        ("wslpath -w " + shell_quote(path)).c_str(), "r");
    if (pipe == nullptr) {
        return path;
    }
    std::array<char, 4096> buffer{};
    std::string result;
    if (fgets(buffer.data(), buffer.size(), pipe) != nullptr) {
        result = buffer.data();
    }
    pclose(pipe);
    while (!result.empty() &&
           (result.back() == '\n' || result.back() == '\r')) {
        result.pop_back();
    }
    return result.empty() ? path : result;
}

EdaCli::EdaCli(std::string executable, std::string session_id)
    : executable_(std::move(executable)),
      session_id_(std::move(session_id)) {}

CliResponse EdaCli::execute(
    const std::vector<std::string>& arguments) const {
    return run(arguments, {}, {});
}

CliResponse EdaCli::invoke(const std::string& code) const {
    return run({"invoke", "--session", session_id_}, "invoke", code);
}

CliResponse EdaCli::validate(const std::string& windows_file) const {
    return run(
        {"format", "validate", "--file", windows_file}, {}, {});
}

CliResponse EdaCli::run(
    const std::vector<std::string>& arguments,
    const std::string& mode,
    const std::string& code) const {
    CliResponse response;

    json arguments_json = json::array();
    for (const std::string& argument : arguments) {
        arguments_json.push_back(argument);
    }

    const std::string powershell_script =
        "[Console]::OutputEncoding="
        "New-Object System.Text.UTF8Encoding($false); "
        "$OutputEncoding=[Console]::OutputEncoding; "
        "$cliArgs=@(ConvertFrom-Json $env:EDA_CLI_ARGS_JSON); "
        "if ($env:EDA_CLI_MODE -eq 'invoke') { "
        "$p=[IO.Path]::Combine([IO.Path]::GetTempPath(),"
        "'eda-cli-'+[guid]::NewGuid().ToString()+'.js'); "
        "[IO.File]::WriteAllText($p,$env:EDA_CLI_CODE); "
        "try { & $env:EDA_CLI_EXE invoke --session "
        "$env:EDA_CLI_SESSION --timeout 180000 --code-file $p | "
        "Out-String -Width 4096 } "
        "finally { Remove-Item $p -Force -ErrorAction SilentlyContinue } "
        "} else { & $env:EDA_CLI_EXE @cliArgs | "
        "Out-String -Width 4096 }";

    std::ostringstream command;
    const std::string windows_executable =
        to_windows_path(executable_);
    command << "cd /mnt/c/Windows/Temp && WSLENV=EDA_CLI_EXE/w:EDA_CLI_ARGS_JSON/w:"
               "EDA_CLI_MODE/w:EDA_CLI_SESSION/w:EDA_CLI_CODE/w "
            << "EDA_CLI_EXE=" << shell_quote(windows_executable)
            << " EDA_CLI_ARGS_JSON=" << shell_quote(arguments_json.dump())
            << " EDA_CLI_MODE=" << shell_quote(mode)
            << " EDA_CLI_SESSION=" << shell_quote(session_id_)
            << " EDA_CLI_CODE=" << shell_quote(code)
            << ' '
            << timeout_prefix(subprocess_timeout_seconds(), 5)
            << "powershell.exe -NoProfile -Command "
            << shell_quote(powershell_script) << " 2>&1";

    FILE* pipe = popen(command.str().c_str(), "r");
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
            response.raw.append(
                buffer.data(), static_cast<std::size_t>(count));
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
    if (json_start == std::string::npos ||
        json_end == std::string::npos || json_end < json_start) {
        response.error = "EDA CLI did not return JSON";
        return response;
    }

    try {
        response.body = json::parse(
            response.raw.substr(json_start, json_end - json_start + 1));
        response.ok = response.body.value("ok", false);
    } catch (const std::exception& error) {
        response.error =
            std::string("JSON parse failed: ") + error.what();
    }

    return response;
}

}  // namespace eda_fixer
