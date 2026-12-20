#include "eda_api.hpp"

#include <array>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <poll.h>
#include <unistd.h>
#endif

#include "process_timeout.hpp"

namespace eda_fixer {

using json = nlohmann::json;

namespace detail {

#ifdef _WIN32

inline std::wstring utf8_to_wide(const std::string& value) {
    if (value.empty()) {
        return {};
    }
    const int size = ::MultiByteToWideChar(
        CP_UTF8,
        MB_ERR_INVALID_CHARS,
        value.data(),
        static_cast<int>(value.size()),
        nullptr,
        0);
    if (size <= 0) {
        return {};
    }
    std::wstring result(static_cast<std::size_t>(size), L'\0');
    ::MultiByteToWideChar(
        CP_UTF8,
        MB_ERR_INVALID_CHARS,
        value.data(),
        static_cast<int>(value.size()),
        result.data(),
        size);
    return result;
}

inline std::string wide_to_utf8(const std::wstring& value) {
    if (value.empty()) {
        return {};
    }
    const int size = ::WideCharToMultiByte(
        CP_UTF8,
        0,
        value.data(),
        static_cast<int>(value.size()),
        nullptr,
        0,
        nullptr,
        nullptr);
    if (size <= 0) {
        return {};
    }
    std::string result(static_cast<std::size_t>(size), '\0');
    ::WideCharToMultiByte(
        CP_UTF8,
        0,
        value.data(),
        static_cast<int>(value.size()),
        result.data(),
        size,
        nullptr,
        nullptr);
    return result;
}

inline std::wstring quote_windows_argument(const std::wstring& value) {
    if (value.empty()) {
        return L"\"\"";
    }
    if (value.find_first_of(L" \t\n\v\"") == std::wstring::npos) {
        return value;
    }

    std::wstring result;
    result.push_back(L'"');

    for (std::size_t index = 0;;) {
        std::size_t backslashes = 0;
        while (index < value.size() && value[index] == L'\\') {
            ++index;
            ++backslashes;
        }

        if (index == value.size()) {
            result.append(backslashes * 2, L'\\');
            result.push_back(L'"');
            break;
        }

        if (value[index] == L'"') {
            result.append(backslashes * 2 + 1, L'\\');
            result.push_back(L'"');
        } else {
            result.append(backslashes, L'\\');
            result.push_back(value[index]);
        }
        ++index;
    }

    return result;
}

struct NativeProcessResult {
    bool started = false;
    bool timed_out = false;
    int exit_code = -1;
    std::string output;
    std::string error;
};

inline NativeProcessResult run_windows_process(
    const std::string& executable,
    const std::vector<std::string>& arguments,
    int timeout_seconds) {
    NativeProcessResult result;

    const std::wstring wide_executable = utf8_to_wide(executable);
    if (wide_executable.empty()) {
        result.error = "empty or invalid EDA CLI executable path";
        return result;
    }

    std::wstring command_line =
        quote_windows_argument(wide_executable);
    for (const std::string& argument : arguments) {
        const std::wstring wide_argument = utf8_to_wide(argument);
        if (wide_argument.empty() && !argument.empty()) {
            result.error = "invalid UTF-8 in EDA CLI arguments";
            return result;
        }
        command_line.push_back(L' ');
        command_line.append(quote_windows_argument(wide_argument));
    }

    SECURITY_ATTRIBUTES security{};
    security.nLength = sizeof(security);
    security.bInheritHandle = TRUE;

    HANDLE read_handle = nullptr;
    HANDLE write_handle = nullptr;
    if (!::CreatePipe(
            &read_handle,
            &write_handle,
            &security,
            0)) {
        result.error = "CreatePipe failed: " +
            std::to_string(static_cast<unsigned long>(::GetLastError()));
        return result;
    }

    if (!::SetHandleInformation(
            read_handle,
            HANDLE_FLAG_INHERIT,
            0)) {
        result.error = "SetHandleInformation failed";
        ::CloseHandle(read_handle);
        ::CloseHandle(write_handle);
        return result;
    }

    HANDLE null_input = ::CreateFileW(
        L"NUL",
        GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        &security,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL,
        nullptr);

    STARTUPINFOW startup{};
    startup.cb = sizeof(startup);
    startup.dwFlags = STARTF_USESTDHANDLES;
    startup.hStdOutput = write_handle;
    startup.hStdError = write_handle;
    startup.hStdInput =
        null_input == INVALID_HANDLE_VALUE
            ? ::GetStdHandle(STD_INPUT_HANDLE)
            : null_input;

    PROCESS_INFORMATION process{};
    const BOOL created = ::CreateProcessW(
        nullptr,
        command_line.data(),
        nullptr,
        nullptr,
        TRUE,
        CREATE_NO_WINDOW,
        nullptr,
        nullptr,
        &startup,
        &process);

    if (null_input != INVALID_HANDLE_VALUE) {
        ::CloseHandle(null_input);
    }
    ::CloseHandle(write_handle);

    if (!created) {
        result.error = "CreateProcessW failed: " +
            std::to_string(static_cast<unsigned long>(::GetLastError()));
        ::CloseHandle(read_handle);
        return result;
    }

    result.started = true;

    auto drain_pipe = [&]() {
        std::array<char, 4096> buffer{};
        for (;;) {
            DWORD available = 0;
            if (!::PeekNamedPipe(
                    read_handle,
                    nullptr,
                    0,
                    nullptr,
                    &available,
                    nullptr) ||
                available == 0) {
                break;
            }

            const DWORD wanted =
                available < buffer.size()
                    ? available
                    : static_cast<DWORD>(buffer.size());
            DWORD read_count = 0;
            if (!::ReadFile(
                    read_handle,
                    buffer.data(),
                    wanted,
                    &read_count,
                    nullptr) ||
                read_count == 0) {
                break;
            }
            result.output.append(buffer.data(), read_count);
        }
    };

    const int effective_timeout =
        timeout_seconds > 0 ? timeout_seconds : 1;
    const auto deadline = std::chrono::steady_clock::now() +
        std::chrono::seconds(effective_timeout);

    for (;;) {
        drain_pipe();

        const DWORD wait_result =
            ::WaitForSingleObject(process.hProcess, 20);
        if (wait_result == WAIT_OBJECT_0) {
            break;
        }
        if (wait_result == WAIT_TIMEOUT) {
            if (std::chrono::steady_clock::now() >= deadline) {
                result.timed_out = true;
                ::TerminateProcess(process.hProcess, 124);
                ::WaitForSingleObject(process.hProcess, 5000);
                break;
            }
            continue;
        }

        result.error = "WaitForSingleObject failed: " +
            std::to_string(static_cast<unsigned long>(::GetLastError()));
        ::TerminateProcess(process.hProcess, 125);
        ::WaitForSingleObject(process.hProcess, 5000);
        break;
    }

    drain_pipe();

    DWORD exit_code = static_cast<DWORD>(-1);
    ::GetExitCodeProcess(process.hProcess, &exit_code);
    result.exit_code = static_cast<int>(exit_code);

    ::CloseHandle(read_handle);
    ::CloseHandle(process.hThread);
    ::CloseHandle(process.hProcess);

    return result;
}

inline bool write_temp_cli_code(
    const std::string& code,
    std::filesystem::path& path,
    std::string& error) {
    std::error_code directory_error;
    const std::filesystem::path temp_directory =
        std::filesystem::temp_directory_path(directory_error);
    if (directory_error) {
        error = "unable to resolve temp directory";
        return false;
    }

    std::array<wchar_t, MAX_PATH> buffer{};
    if (::GetTempFileNameW(
            temp_directory.c_str(),
            L"eda",
            0,
            buffer.data()) == 0) {
        error = "GetTempFileNameW failed: " +
            std::to_string(static_cast<unsigned long>(::GetLastError()));
        return false;
    }

    path = std::filesystem::path(buffer.data());
    std::ofstream output(
        path,
        std::ios::binary | std::ios::trunc);
    if (!output) {
        error = "unable to open temporary EDA CLI code file";
        return false;
    }

    output.write(
        code.data(),
        static_cast<std::streamsize>(code.size()));
    output.close();
    if (!output) {
        error = "unable to write temporary EDA CLI code file";
        std::error_code remove_error;
        std::filesystem::remove(path, remove_error);
        return false;
    }

    return true;
}

#endif

}  // namespace detail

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

#ifdef _WIN32
std::string to_windows_path(const std::string& path) {
    return path;
}
#else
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
#endif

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

#ifdef _WIN32
    std::vector<std::string> native_arguments = arguments;
    std::filesystem::path temporary_code_file;

    if (mode == "invoke") {
        std::string temp_error;
        if (!detail::write_temp_cli_code(
                code,
                temporary_code_file,
                temp_error)) {
            response.error = temp_error;
            return response;
        }

        native_arguments.push_back("--timeout");
        native_arguments.push_back("180000");
        native_arguments.push_back("--code-file");
        native_arguments.push_back(
            detail::wide_to_utf8(temporary_code_file.wstring()));
    }

    const detail::NativeProcessResult native_result =
        detail::run_windows_process(
            executable_,
            native_arguments,
            subprocess_timeout_seconds() + 5);

    if (!temporary_code_file.empty()) {
        std::error_code remove_error;
        std::filesystem::remove(
            temporary_code_file,
            remove_error);
    }

    response.raw = native_result.output;
    response.exit_code = native_result.exit_code;

    if (!native_result.started) {
        response.error = native_result.error.empty()
            ? "unable to start EDA CLI"
            : native_result.error;
        return response;
    }
    if (native_result.timed_out) {
        response.error = "EDA CLI timed out";
        return response;
    }
    if (!native_result.error.empty()) {
        response.error = native_result.error;
        return response;
    }
#else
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
#endif

    const std::size_t json_start = response.raw.find("{\"ok\":");
    const std::size_t json_end = response.raw.rfind('}');
    if (json_start == std::string::npos ||
        json_end == std::string::npos ||
        json_end < json_start) {
        response.error = "EDA CLI did not return JSON";
        return response;
    }

    try {
        response.body = json::parse(
            response.raw.substr(
                json_start,
                json_end - json_start + 1));
        response.ok = response.body.value("ok", false);
        response.error.clear();
    } catch (const std::exception& error) {
        response.error =
            std::string("JSON parse failed: ") + error.what();
    }

    return response;
}

}  // namespace eda_fixer
