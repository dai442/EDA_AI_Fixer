#pragma once

#include <array>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <string>
#include <thread>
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
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace eda_fixer {

struct ProcessRunOptions {
    int timeout_seconds = 0;
    bool honor_interruption = false;
    std::function<bool()> interruption_requested;
    std::function<int()> interruption_signal;
    std::string heartbeat_label;
    int heartbeat_seconds = 5;
};

struct CapturedProcessResult {
    bool started = false;
    bool timed_out = false;
    bool interrupted = false;
    int interrupt_signal = 0;
    int exit_code = -1;
    std::string raw;
    std::string error;
};

namespace process_detail {

inline bool interruption_requested(
    const ProcessRunOptions& options) {
    return options.honor_interruption &&
        options.interruption_requested &&
        options.interruption_requested();
}

inline int interruption_signal(
    const ProcessRunOptions& options) {
    if (!options.interruption_signal) {
        return 0;
    }
    return options.interruption_signal();
}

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

inline bool windows_file_uses_python_shebang(
    const std::filesystem::path& executable) {
    std::ifstream input(executable, std::ios::binary);
    if (!input) {
        return false;
    }

    char header[256]{};
    input.read(header, sizeof(header) - 1);
    const std::streamsize count = input.gcount();
    if (count < 2 || header[0] != '#' || header[1] != '!') {
        return false;
    }

    std::string line(
        header,
        static_cast<std::size_t>(count));
    const std::size_t newline = line.find_first_of("\r\n");
    if (newline != std::string::npos) {
        line.resize(newline);
    }

    for (char& ch : line) {
        if (ch >= 'A' && ch <= 'Z') {
            ch = static_cast<char>(ch - 'A' + 'a');
        }
    }
    return line.find("python") != std::string::npos;
}

inline std::wstring build_windows_command_line(
    const std::filesystem::path& executable,
    const std::vector<std::string>& arguments,
    std::string& error) {
    const std::wstring wide_executable =
        utf8_to_wide(executable.string());
    if (wide_executable.empty()) {
        error = "empty or invalid executable path";
        return {};
    }

    std::wstring command_line;
    if (windows_file_uses_python_shebang(executable)) {
        const char* override_python =
            std::getenv("EDA_FIXER_PYTHON");
        const std::string python =
            override_python != nullptr && *override_python != '\0'
                ? std::string(override_python)
                : std::string("python.exe");
        const std::wstring wide_python = utf8_to_wide(python);
        if (wide_python.empty()) {
            error = "invalid Python interpreter path";
            return {};
        }
        command_line = quote_windows_argument(wide_python);
        command_line.push_back(L' ');
        command_line.append(
            quote_windows_argument(wide_executable));
    } else {
        command_line = quote_windows_argument(wide_executable);
    }

    for (const std::string& argument : arguments) {
        const std::wstring wide_argument = utf8_to_wide(argument);
        if (wide_argument.empty() && !argument.empty()) {
            error = "invalid UTF-8 in process argument";
            return {};
        }
        command_line.push_back(L' ');
        command_line.append(
            quote_windows_argument(wide_argument));
    }

    return command_line;
}
inline std::string windows_error_text(DWORD code) {
    return "Windows error " + std::to_string(code);
}

inline bool drain_windows_pipe(
    HANDLE read_handle,
    std::string& output,
    bool& closed) {
    std::array<char, 4096> buffer{};
    closed = false;

    for (;;) {
        DWORD available = 0;
        if (!::PeekNamedPipe(
                read_handle,
                nullptr,
                0,
                nullptr,
                &available,
                nullptr)) {
            const DWORD error = ::GetLastError();
            closed = error == ERROR_BROKEN_PIPE ||
                error == ERROR_PIPE_NOT_CONNECTED;
            return closed;
        }

        if (available == 0) {
            return false;
        }

        const DWORD wanted =
            available < static_cast<DWORD>(buffer.size())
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
            const DWORD error = ::GetLastError();
            closed = error == ERROR_BROKEN_PIPE ||
                error == ERROR_PIPE_NOT_CONNECTED;
            return closed;
        }

        output.append(buffer.data(), read_count);
    }
}

inline void terminate_windows_process(
    HANDLE process,
    HANDLE job,
    UINT exit_code) {
    if (job != nullptr) {
        ::TerminateJobObject(job, exit_code);
    } else {
        ::TerminateProcess(process, exit_code);
    }
}

inline CapturedProcessResult run_capture_windows(
    const std::filesystem::path& executable,
    const std::vector<std::string>& arguments,
    const ProcessRunOptions& options) {
    CapturedProcessResult result;

    std::string command_error;
    std::wstring command_line = build_windows_command_line(
        executable,
        arguments,
        command_error);
    if (command_line.empty()) {
        result.error = command_error;
        return result;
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
            windows_error_text(::GetLastError());
        return result;
    }

    if (!::SetHandleInformation(
            read_handle,
            HANDLE_FLAG_INHERIT,
            0)) {
        result.error = "SetHandleInformation failed: " +
            windows_error_text(::GetLastError());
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
        CREATE_NO_WINDOW | CREATE_SUSPENDED,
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
            windows_error_text(::GetLastError());
        ::CloseHandle(read_handle);
        return result;
    }

    HANDLE job = ::CreateJobObjectW(nullptr, nullptr);
    if (job != nullptr &&
        !::AssignProcessToJobObject(job, process.hProcess)) {
        ::CloseHandle(job);
        job = nullptr;
    }

    if (::ResumeThread(process.hThread) == static_cast<DWORD>(-1)) {
        result.error = "ResumeThread failed: " +
            windows_error_text(::GetLastError());
        terminate_windows_process(process.hProcess, job, 125);
        ::WaitForSingleObject(process.hProcess, 5000);
        ::CloseHandle(read_handle);
        if (job != nullptr) {
            ::CloseHandle(job);
        }
        ::CloseHandle(process.hThread);
        ::CloseHandle(process.hProcess);
        return result;
    }

    result.started = true;

    const bool has_timeout = options.timeout_seconds > 0;
    const auto deadline = std::chrono::steady_clock::now() +
        std::chrono::seconds(
            has_timeout ? options.timeout_seconds : 1);
    const int heartbeat_seconds =
        options.heartbeat_seconds > 0
            ? options.heartbeat_seconds
            : 5;
    const auto started_at = std::chrono::steady_clock::now();
    auto last_heartbeat = started_at;

    for (;;) {
        bool pipe_closed = false;
        drain_windows_pipe(
            read_handle,
            result.raw,
            pipe_closed);

        const DWORD wait_result =
            ::WaitForSingleObject(process.hProcess, 20);

        if (wait_result == WAIT_OBJECT_0) {
            break;
        }

        if (wait_result == WAIT_FAILED) {
            result.error = "WaitForSingleObject failed: " +
                windows_error_text(::GetLastError());
            terminate_windows_process(process.hProcess, job, 125);
            ::WaitForSingleObject(process.hProcess, 5000);
            break;
        }

        const auto now = std::chrono::steady_clock::now();

        if (interruption_requested(options)) {
            result.interrupted = true;
            result.interrupt_signal = interruption_signal(options);
            terminate_windows_process(
                process.hProcess,
                job,
                static_cast<UINT>(128 + result.interrupt_signal));
            ::WaitForSingleObject(process.hProcess, 5000);
            break;
        }

        if (has_timeout && now >= deadline) {
            result.timed_out = true;
            terminate_windows_process(process.hProcess, job, 124);
            ::WaitForSingleObject(process.hProcess, 5000);
            break;
        }

        if (!options.heartbeat_label.empty() &&
            now - last_heartbeat >=
                std::chrono::seconds(heartbeat_seconds)) {
            const auto elapsed =
                std::chrono::duration_cast<std::chrono::seconds>(
                    now - started_at)
                    .count();
            std::cerr << options.heartbeat_label
                      << " (" << elapsed << "s)\n";
            last_heartbeat = now;
        }
    }

    bool pipe_closed = false;
    drain_windows_pipe(
        read_handle,
        result.raw,
        pipe_closed);
    std::this_thread::sleep_for(
        std::chrono::milliseconds(20));
    drain_windows_pipe(
        read_handle,
        result.raw,
        pipe_closed);

    if (result.interrupted) {
        result.exit_code = 128 + result.interrupt_signal;
    } else if (result.timed_out) {
        result.exit_code = 124;
    } else if (!result.error.empty()) {
        result.exit_code = 125;
    } else {
        DWORD exit_code = static_cast<DWORD>(-1);
        if (::GetExitCodeProcess(process.hProcess, &exit_code)) {
            result.exit_code = static_cast<int>(exit_code);
        }
    }

    ::CloseHandle(read_handle);
    if (job != nullptr) {
        ::CloseHandle(job);
    }
    ::CloseHandle(process.hThread);
    ::CloseHandle(process.hProcess);

    return result;
}

#else

inline bool drain_pipe_fd(
    int descriptor,
    std::string& output) {
    std::array<char, 4096> buffer{};
    for (;;) {
        const ssize_t count =
            ::read(descriptor, buffer.data(), buffer.size());
        if (count > 0) {
            output.append(
                buffer.data(),
                static_cast<std::size_t>(count));
            continue;
        }
        if (count == 0) {
            return true;
        }
        if (errno == EINTR) {
            continue;
        }
        if (errno == EAGAIN || errno == EWOULDBLOCK) {
            return false;
        }
        return true;
    }
}

inline void try_reap(
    pid_t pid,
    int& status,
    bool& reaped) {
    if (reaped) {
        return;
    }
    pid_t waited = 0;
    do {
        waited = ::waitpid(pid, &status, WNOHANG);
    } while (waited < 0 && errno == EINTR);
    if (waited == pid) {
        reaped = true;
    }
}

inline void signal_process_group(
    pid_t pid,
    int signal_number) {
    if (::kill(-pid, signal_number) != 0) {
        ::kill(pid, signal_number);
    }
}

inline void terminate_posix_child(
    pid_t pid,
    int& status,
    bool& reaped) {
    signal_process_group(pid, SIGTERM);
    const auto grace_deadline =
        std::chrono::steady_clock::now() +
        std::chrono::seconds(2);

    while (!reaped &&
           std::chrono::steady_clock::now() < grace_deadline) {
        try_reap(pid, status, reaped);
        if (!reaped) {
            std::this_thread::sleep_for(
                std::chrono::milliseconds(50));
        }
    }

    if (!reaped) {
        signal_process_group(pid, SIGKILL);
        while (!reaped) {
            const pid_t waited = ::waitpid(pid, &status, 0);
            if (waited == pid) {
                reaped = true;
            } else if (waited < 0 && errno != EINTR) {
                break;
            }
        }
    }
}

inline CapturedProcessResult run_capture_posix(
    const std::filesystem::path& executable,
    const std::vector<std::string>& arguments,
    const ProcessRunOptions& options) {
    CapturedProcessResult result;

    if (interruption_requested(options)) {
        result.started = true;
        result.interrupted = true;
        result.interrupt_signal = interruption_signal(options);
        result.exit_code = 128 + result.interrupt_signal;
        result.raw = "interrupted before starting subprocess\n";
        return result;
    }

    int output_pipe[2] = {-1, -1};
    if (::pipe(output_pipe) != 0) {
        result.error = "pipe failed";
        return result;
    }

    const std::string executable_path = executable.string();
    std::vector<char*> child_arguments;
    child_arguments.reserve(arguments.size() + 2);
    child_arguments.push_back(
        const_cast<char*>(executable_path.c_str()));
    for (const std::string& argument : arguments) {
        child_arguments.push_back(
            const_cast<char*>(argument.c_str()));
    }
    child_arguments.push_back(nullptr);

    const pid_t child = ::fork();
    if (child < 0) {
        ::close(output_pipe[0]);
        ::close(output_pipe[1]);
        result.error = "fork failed";
        return result;
    }

    if (child == 0) {
        ::setpgid(0, 0);
        std::signal(SIGINT, SIG_DFL);
        std::signal(SIGTERM, SIG_DFL);
        std::signal(SIGPIPE, SIG_DFL);
        ::close(output_pipe[0]);
        ::dup2(output_pipe[1], STDOUT_FILENO);
        ::dup2(output_pipe[1], STDERR_FILENO);
        if (output_pipe[1] > STDERR_FILENO) {
            ::close(output_pipe[1]);
        }
        ::execvp(
            executable_path.c_str(),
            child_arguments.data());
        const char* message =
            "exec failed for requested subprocess\n";
        ::write(
            STDERR_FILENO,
            message,
            std::strlen(message));
        ::_exit(127);
    }

    result.started = true;
    ::close(output_pipe[1]);
    ::setpgid(child, child);

    const int flags =
        ::fcntl(output_pipe[0], F_GETFL, 0);
    if (flags >= 0) {
        ::fcntl(
            output_pipe[0],
            F_SETFL,
            flags | O_NONBLOCK);
    }

    const bool has_timeout = options.timeout_seconds > 0;
    const auto started = std::chrono::steady_clock::now();
    const auto timeout_deadline = started +
        std::chrono::seconds(
            has_timeout ? options.timeout_seconds : 1);
    const int heartbeat_seconds =
        options.heartbeat_seconds > 0
            ? options.heartbeat_seconds
            : 5;
    auto last_heartbeat = started;

    std::chrono::steady_clock::time_point child_exit_time{};
    bool child_exit_seen = false;
    int status = 0;
    bool reaped = false;
    bool output_closed = false;
    bool interrupted = false;
    bool timed_out = false;

    while (true) {
        if (!output_closed) {
            pollfd item{};
            item.fd = output_pipe[0];
            item.events = POLLIN | POLLHUP;
            const int ready = ::poll(&item, 1, 100);

            if (ready == 0) {
                const auto now =
                    std::chrono::steady_clock::now();
                if (!options.heartbeat_label.empty() &&
                    now - last_heartbeat >=
                        std::chrono::seconds(heartbeat_seconds)) {
                    const auto elapsed =
                        std::chrono::duration_cast<
                            std::chrono::seconds>(
                                now - started)
                            .count();
                    std::cerr << options.heartbeat_label
                              << " (" << elapsed << "s)\n";
                    last_heartbeat = now;
                }
            } else if (
                ready > 0 &&
                (item.revents &
                 (POLLIN | POLLHUP | POLLERR)) != 0) {
                output_closed = drain_pipe_fd(
                    output_pipe[0],
                    result.raw);
            }
        } else {
            std::this_thread::sleep_for(
                std::chrono::milliseconds(50));
        }

        try_reap(child, status, reaped);
        const auto now = std::chrono::steady_clock::now();

        if (reaped && output_closed) {
            break;
        }
        if (reaped) {
            if (!child_exit_seen) {
                child_exit_time = now;
                child_exit_seen = true;
            } else if (
                now - child_exit_time >=
                std::chrono::milliseconds(250)) {
                break;
            }
        }

        if (!interrupted && interruption_requested(options)) {
            interrupted = true;
            break;
        }
        if (has_timeout && now >= timeout_deadline) {
            timed_out = true;
            break;
        }
    }

    if (interrupted || timed_out) {
        terminate_posix_child(child, status, reaped);
    }

    ::close(output_pipe[0]);

    result.interrupted = interrupted;
    result.interrupt_signal =
        interrupted ? interruption_signal(options) : 0;
    result.timed_out = timed_out;

    if (interrupted) {
        result.exit_code = 128 + result.interrupt_signal;
    } else if (timed_out) {
        result.exit_code = 124;
    } else if (WIFEXITED(status)) {
        result.exit_code = WEXITSTATUS(status);
    } else if (WIFSIGNALED(status)) {
        result.exit_code = 128 + WTERMSIG(status);
    } else {
        result.exit_code = 1;
    }

    return result;
}

#endif

}  // namespace process_detail

inline unsigned long current_process_id() {
#ifdef _WIN32
    return static_cast<unsigned long>(::GetCurrentProcessId());
#else
    return static_cast<unsigned long>(::getpid());
#endif
}

inline bool set_environment_variable(
    const std::string& name,
    const std::string& value) {
#ifdef _WIN32
    const std::wstring wide_name =
        process_detail::utf8_to_wide(name);
    const std::wstring wide_value =
        process_detail::utf8_to_wide(value);
    if (wide_name.empty()) {
        return false;
    }
    return ::SetEnvironmentVariableW(
        wide_name.c_str(),
        wide_value.empty() ? nullptr : wide_value.c_str()) != 0;
#else
    return ::setenv(
        name.c_str(),
        value.c_str(),
        1) == 0;
#endif
}

inline std::filesystem::path executable_directory() {
#ifdef _WIN32
    std::array<wchar_t, 32768> buffer{};
    const DWORD length = ::GetModuleFileNameW(
        nullptr,
        buffer.data(),
        static_cast<DWORD>(buffer.size()));
    if (length == 0 ||
        length >= static_cast<DWORD>(buffer.size())) {
        return std::filesystem::current_path();
    }
    return std::filesystem::path(
        std::wstring(buffer.data(), length))
        .parent_path();
#else
    std::error_code error;
    const std::filesystem::path executable =
        std::filesystem::read_symlink(
            "/proc/self/exe",
            error);
    return error
        ? std::filesystem::current_path()
        : executable.parent_path();
#endif
}

inline std::filesystem::path tool_executable_path(
    const std::string& name) {
#ifdef _WIN32
    const std::filesystem::path directory = executable_directory();
    const std::filesystem::path exact = directory / name;
    std::error_code exact_error;
    if (std::filesystem::is_regular_file(exact, exact_error) &&
        !exact_error) {
        return exact;
    }

    std::string filename = name;
    std::string lower = filename;
    for (char& ch : lower) {
        if (ch >= 'A' && ch <= 'Z') {
            ch = static_cast<char>(ch - 'A' + 'a');
        }
    }
    if (lower.size() < 4 ||
        lower.substr(lower.size() - 4) != ".exe") {
        filename += ".exe";
    }
    return directory / filename;
#else
    return executable_directory() / name;
#endif
}
inline std::string default_python_executable() {
    if (const char* override_path =
            std::getenv("EDA_FIXER_PYTHON")) {
        if (*override_path != '\0') {
            return override_path;
        }
    }
#ifdef _WIN32
    return "python.exe";
#else
    return "python3";
#endif
}

inline CapturedProcessResult run_process_capture(
    const std::filesystem::path& executable,
    const std::vector<std::string>& arguments,
    const ProcessRunOptions& options = {}) {
#ifdef _WIN32
    return process_detail::run_capture_windows(
        executable,
        arguments,
        options);
#else
    return process_detail::run_capture_posix(
        executable,
        arguments,
        options);
#endif
}

inline int run_process_inherit(
    const std::filesystem::path& executable,
    const std::vector<std::string>& arguments) {
#ifdef _WIN32
    std::string error;
    std::wstring command_line =
        process_detail::build_windows_command_line(
            executable,
            arguments,
            error);
    if (command_line.empty()) {
        std::cerr << error << '\n';
        return 1;
    }

    STARTUPINFOW startup{};
    startup.cb = sizeof(startup);
    PROCESS_INFORMATION process{};

    if (!::CreateProcessW(
            nullptr,
            command_line.data(),
            nullptr,
            nullptr,
            TRUE,
            0,
            nullptr,
            nullptr,
            &startup,
            &process)) {
        std::cerr << "CreateProcessW failed: "
                  << process_detail::windows_error_text(
                         ::GetLastError())
                  << '\n';
        return 1;
    }

    ::WaitForSingleObject(process.hProcess, INFINITE);
    DWORD exit_code = 1;
    ::GetExitCodeProcess(process.hProcess, &exit_code);
    ::CloseHandle(process.hThread);
    ::CloseHandle(process.hProcess);
    return static_cast<int>(exit_code);
#else
    const std::string executable_path = executable.string();
    std::vector<char*> argv;
    argv.reserve(arguments.size() + 2);
    argv.push_back(const_cast<char*>(executable_path.c_str()));
    for (const std::string& argument : arguments) {
        argv.push_back(const_cast<char*>(argument.c_str()));
    }
    argv.push_back(nullptr);

    ::execv(executable_path.c_str(), argv.data());
    std::cerr << "Failed to execute " << executable << '\n';
    return 1;
#endif
}

}  // namespace eda_fixer
