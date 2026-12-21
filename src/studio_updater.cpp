#include "studio_updater.hpp"

#include "process_runner.hpp"

#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace {

namespace fs = std::filesystem;

struct UpdateCommand {
    fs::path root;
    fs::path asset;
    std::string version;
    std::string layout;
    std::string sha256;
    std::uint64_t size = 0;
    unsigned long wait_pid = 0;
    unsigned long wait_parent_pid = 0;
};

#ifdef _WIN32

std::string wide_to_utf8(const std::wstring& value) {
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
        nullptr
    );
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
        nullptr
    );
    return result;
}

std::string environment_value(const char* name) {
    const std::wstring wide_name =
        eda_fixer::process_detail::utf8_to_wide(name);
    if (wide_name.empty()) {
        return {};
    }
    const DWORD size = ::GetEnvironmentVariableW(
        wide_name.c_str(),
        nullptr,
        0
    );
    if (size == 0) {
        return {};
    }
    std::wstring value(size, L'\0');
    const DWORD copied = ::GetEnvironmentVariableW(
        wide_name.c_str(),
        value.data(),
        size
    );
    if (copied == 0) {
        return {};
    }
    value.resize(copied);
    return wide_to_utf8(value);
}

fs::path path_from_utf8(const std::string& value) {
    return fs::path(
        eda_fixer::process_detail::utf8_to_wide(value)
    );
}

std::string path_to_utf8(const fs::path& path) {
    return wide_to_utf8(path.wstring());
}

#else

std::string environment_value(const char* name) {
    const char* value = std::getenv(name);
    return value == nullptr ? std::string{} : std::string(value);
}

fs::path path_from_utf8(const std::string& value) {
    return fs::u8path(value);
}

std::string path_to_utf8(const fs::path& path) {
    return path.string();
}

#endif

bool parse_ulong(const std::string& text, unsigned long& value) {
    if (text.empty()) {
        return false;
    }
    try {
        std::size_t consumed = 0;
        const unsigned long parsed =
            std::stoul(text, &consumed, 10);
        if (consumed != text.size()) {
            return false;
        }
        value = parsed;
        return true;
    } catch (const std::exception&) {
        return false;
    }
}

bool parse_u64(const std::string& text, std::uint64_t& value) {
    if (text.empty()) {
        return false;
    }
    try {
        std::size_t consumed = 0;
        const unsigned long long parsed =
            std::stoull(text, &consumed, 10);
        if (consumed != text.size()) {
            return false;
        }
        value = static_cast<std::uint64_t>(parsed);
        return true;
    } catch (const std::exception&) {
        return false;
    }
}

bool parse_update_command(
    const std::vector<std::string>& arguments,
    UpdateCommand& command
) {
    if (arguments.size() < 2) {
        return false;
    }
    for (std::size_t index = 1; index < arguments.size();) {
        if (index + 1 >= arguments.size()) {
            return false;
        }
        const std::string& flag = arguments[index];
        const std::string& value = arguments[index + 1];
        if (flag == "--root") {
            command.root = path_from_utf8(value);
        } else if (flag == "--asset") {
            command.asset = path_from_utf8(value);
        } else if (flag == "--version") {
            command.version = value;
        } else if (flag == "--layout") {
            command.layout = value;
        } else if (flag == "--sha256") {
            command.sha256 = value;
        } else if (flag == "--size") {
            if (!parse_u64(value, command.size)) {
                return false;
            }
        } else if (flag == "--wait-pid") {
            if (!parse_ulong(value, command.wait_pid)) {
                return false;
            }
        } else if (flag == "--wait-parent-pid") {
            if (!parse_ulong(value, command.wait_parent_pid)) {
                return false;
            }
        } else {
            return false;
        }
        index += 2;
    }
    return !command.root.empty() &&
           !command.asset.empty() &&
           !command.version.empty() &&
           command.size > 0 &&
           (command.layout == "installed" ||
            command.layout == "portable");
}

#ifdef _WIN32

fs::path user_data_root(const fs::path& root) {
    const std::string local_app_data =
        environment_value("LOCALAPPDATA");
    if (!local_app_data.empty()) {
        return path_from_utf8(local_app_data) / "EDA_AI_Fixer";
    }
    return root / "data";
}

std::wstring quote_windows_argument(const std::wstring& argument) {
    if (argument.empty()) {
        return L"\"\"";
    }
    const bool needs_quotes = std::any_of(
        argument.begin(),
        argument.end(),
        [](wchar_t ch) {
            return ch == L' ' || ch == L'\t' || ch == L'"';
        }
    );
    if (!needs_quotes) {
        return argument;
    }

    std::wstring output;
    output.push_back(L'"');
    std::size_t backslashes = 0;
    for (const wchar_t ch : argument) {
        if (ch == L'\\') {
            ++backslashes;
            continue;
        }
        if (ch == L'"') {
            output.append(backslashes * 2 + 1, L'\\');
            output.push_back(L'"');
            backslashes = 0;
            continue;
        }
        output.append(backslashes, L'\\');
        backslashes = 0;
        output.push_back(ch);
    }
    output.append(backslashes * 2, L'\\');
    output.push_back(L'"');
    return output;
}

bool create_hidden_process(
    const fs::path& executable,
    const std::vector<std::string>& arguments,
    const fs::path& working_directory,
    PROCESS_INFORMATION& process_info
) {
    const std::wstring wide_executable = executable.wstring();
    std::wstring command_line =
        quote_windows_argument(wide_executable);
    for (const std::string& argument : arguments) {
        command_line.push_back(L' ');
        command_line += quote_windows_argument(
            eda_fixer::process_detail::utf8_to_wide(argument)
        );
    }
    std::vector<wchar_t> mutable_command(
        command_line.begin(),
        command_line.end()
    );
    mutable_command.push_back(L'\0');

    STARTUPINFOW startup{};
    startup.cb = sizeof(startup);
    const std::wstring wide_cwd = working_directory.wstring();
    process_info = {};
    return ::CreateProcessW(
        wide_executable.c_str(),
        mutable_command.data(),
        nullptr,
        nullptr,
        FALSE,
        CREATE_NO_WINDOW,
        nullptr,
        wide_cwd.empty() ? nullptr : wide_cwd.c_str(),
        &startup,
        &process_info
    ) != 0;
}

bool launch_hidden_process(
    const fs::path& executable,
    const std::vector<std::string>& arguments,
    const fs::path& working_directory
) {
    PROCESS_INFORMATION process_info{};
    if (!create_hidden_process(
            executable,
            arguments,
            working_directory,
            process_info)) {
        return false;
    }
    ::CloseHandle(process_info.hThread);
    ::CloseHandle(process_info.hProcess);
    return true;
}

bool run_hidden_process_and_wait(
    const fs::path& executable,
    const std::vector<std::string>& arguments,
    const fs::path& working_directory,
    unsigned long timeout_ms,
    unsigned long& exit_code
) {
    PROCESS_INFORMATION process_info{};
    if (!create_hidden_process(
            executable,
            arguments,
            working_directory,
            process_info)) {
        return false;
    }

    const unsigned long wait = ::WaitForSingleObject(
        process_info.hProcess,
        timeout_ms
    );
    bool completed = wait == WAIT_OBJECT_0;
    if (!completed) {
        ::TerminateProcess(process_info.hProcess, 1);
        ::WaitForSingleObject(process_info.hProcess, 5000);
        exit_code = 1;
    } else {
        DWORD code = 1;
        if (::GetExitCodeProcess(
                process_info.hProcess,
                &code)) {
            exit_code = static_cast<unsigned long>(code);
        } else {
            completed = false;
            exit_code = 1;
        }
    }
    ::CloseHandle(process_info.hThread);
    ::CloseHandle(process_info.hProcess);
    return completed;
}

bool launch_hidden_process_and_verify(
    const fs::path& executable,
    const std::vector<std::string>& arguments,
    const fs::path& working_directory,
    unsigned long verify_ms
) {
    PROCESS_INFORMATION process_info{};
    if (!create_hidden_process(
            executable,
            arguments,
            working_directory,
            process_info)) {
        return false;
    }
    const unsigned long wait = ::WaitForSingleObject(
        process_info.hProcess,
        verify_ms
    );
    const bool alive = wait == WAIT_TIMEOUT;
    ::CloseHandle(process_info.hThread);
    ::CloseHandle(process_info.hProcess);
    return alive;
}

bool wait_for_pid_exit(unsigned long pid, unsigned long timeout_ms) {
    if (pid == 0) {
        return true;
    }
    HANDLE handle = ::OpenProcess(
        SYNCHRONIZE,
        FALSE,
        static_cast<DWORD>(pid)
    );
    if (handle == nullptr) {
        return ::GetLastError() == ERROR_INVALID_PARAMETER;
    }
    const unsigned long wait = ::WaitForSingleObject(
        handle,
        timeout_ms
    );
    ::CloseHandle(handle);
    return wait == WAIT_OBJECT_0;
}

fs::path current_executable_path() {
    std::wstring buffer(32768, L'\0');
    const DWORD size = ::GetModuleFileNameW(
        nullptr,
        buffer.data(),
        static_cast<DWORD>(buffer.size())
    );
    if (size == 0 || size >= buffer.size()) {
        return {};
    }
    buffer.resize(size);
    return fs::path(buffer);
}

fs::path updater_work_dir(const fs::path& root) {
    return user_data_root(root) / "updates" / "updater";
}

void log_update(const fs::path& root, const std::string& message) {
    std::error_code error;
    const fs::path log_path =
        user_data_root(root) / "logs" / "update.log";
    fs::create_directories(log_path.parent_path(), error);
    std::ofstream output(
        log_path,
        std::ios::app | std::ios::binary
    );
    if (output) {
        output << message << '\n';
    }
}

bool path_is_within(const fs::path& parent, const fs::path& child) {
    std::error_code error;
    const fs::path normalized_parent =
        fs::weakly_canonical(parent, error);
    if (error) {
        return false;
    }
    const fs::path normalized_child =
        fs::weakly_canonical(child, error);
    if (error) {
        return false;
    }
    const fs::path relative = fs::relative(
        normalized_child,
        normalized_parent,
        error
    );
    if (error || relative.empty()) {
        return false;
    }
    for (const fs::path& part : relative) {
        if (part == fs::path("..")) {
            return false;
        }
    }
    return true;
}

bool validate_update_asset(
    const UpdateCommand& command,
    std::string& error_message
) {
    const fs::path updates_root =
        user_data_root(command.root) / "updates";
    if (!path_is_within(updates_root, command.asset)) {
        error_message =
            "Update asset is outside the trusted update directory.";
        return false;
    }
    std::error_code error;
    if (!fs::is_regular_file(command.asset, error) || error) {
        error_message = "Update asset does not exist.";
        return false;
    }
    const std::uint64_t actual_size =
        static_cast<std::uint64_t>(
            fs::file_size(command.asset, error)
        );
    if (error || actual_size != command.size) {
        error_message = "Update asset size mismatch.";
        return false;
    }
    const std::wstring expected_name =
        command.layout == "installed"
            ? L"EDA-AI-Fixer-Setup.exe"
            : L"EDA-AI-Fixer-portable.zip";
    if (command.asset.filename().wstring() != expected_name) {
        error_message = "Unexpected update asset filename.";
        return false;
    }
    return true;
}

bool launch_app_and_verify(const fs::path& root) {
    const fs::path launcher = root / "EDA-AI-Fixer.exe";
    return launch_hidden_process_and_verify(
        launcher,
        {},
        root,
        3000
    );
}

bool apply_installed_update(const UpdateCommand& command) {
    const fs::path work = updater_work_dir(command.root);
    const std::vector<std::string> arguments = {
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/CLOSEAPPLICATIONS",
        "/FORCECLOSEAPPLICATIONS",
    };
    unsigned long exit_code = 1;
    const bool completed = run_hidden_process_and_wait(
        command.asset,
        arguments,
        work,
        900000,
        exit_code
    );
    if (!completed || exit_code != 0) {
        log_update(
            command.root,
            "Installed update failed. setup_exit_code=" +
                std::to_string(exit_code)
        );
        launch_app_and_verify(command.root);
        return false;
    }
    const bool started = launch_app_and_verify(command.root);
    log_update(
        command.root,
        started
            ? "Installed update completed and relaunched."
            : "Installed update finished, relaunch not confirmed."
    );
    return started;
}

bool copy_preserved_user_files(
    const fs::path& old_root,
    const fs::path& new_root
) {
    const std::vector<std::string> names = {
        ".env.local",
        "models.json",
        "rules.json",
        "device-semantics.json",
    };
    for (const std::string& name : names) {
        const fs::path source = old_root / fs::path(name);
        std::error_code error;
        if (!fs::is_regular_file(source, error) || error) {
            continue;
        }
        const fs::path destination = new_root / fs::path(name);
        fs::copy_file(
            source,
            destination,
            fs::copy_options::overwrite_existing,
            error
        );
        if (error) {
            return false;
        }
    }
    return true;
}

bool apply_portable_update(const UpdateCommand& command) {
    const fs::path root = command.root;
    const std::wstring token =
        std::to_wstring(::GetCurrentProcessId()) + L"-" +
        std::to_wstring(::GetTickCount64());
    const fs::path staging =
        root.parent_path() /
        (root.filename().wstring() + L".update-staging-" + token);
    const fs::path backup =
        root.parent_path() /
        (root.filename().wstring() + L".update-backup-" + token);

    std::error_code error;
    fs::remove_all(staging, error);
    fs::create_directories(staging, error);
    if (error) {
        log_update(root, "Cannot create portable staging directory.");
        launch_app_and_verify(root);
        return false;
    }

    std::string system_root = environment_value("SystemRoot");
    if (system_root.empty()) {
        system_root = "C:\\Windows";
    }
    const fs::path tar_exe =
        path_from_utf8(system_root) / "System32" / "tar.exe";

    unsigned long exit_code = 1;
    const bool extracted = run_hidden_process_and_wait(
        tar_exe,
        {
            "-xf",
            path_to_utf8(command.asset),
            "-C",
            path_to_utf8(staging),
        },
        updater_work_dir(root),
        300000,
        exit_code
    );
    if (!extracted || exit_code != 0) {
        log_update(root, "Portable archive extraction failed.");
        fs::remove_all(staging, error);
        launch_app_and_verify(root);
        return false;
    }

    if (
        !fs::is_regular_file(
            staging / "EDA-AI-Fixer.exe",
            error
        ) ||
        error
    ) {
        log_update(root, "Extracted portable package is incomplete.");
        fs::remove_all(staging, error);
        launch_app_and_verify(root);
        return false;
    }

    if (!copy_preserved_user_files(root, staging)) {
        log_update(root, "Cannot preserve local user configuration.");
        fs::remove_all(staging, error);
        launch_app_and_verify(root);
        return false;
    }

    fs::rename(root, backup, error);
    if (error) {
        log_update(
            root,
            "Cannot move current portable directory: " +
                error.message()
        );
        fs::remove_all(staging, error);
        launch_app_and_verify(root);
        return false;
    }

    fs::rename(staging, root, error);
    if (error) {
        log_update(
            root,
            "Cannot activate new portable directory: " +
                error.message()
        );
        std::error_code rollback_error;
        fs::rename(backup, root, rollback_error);
        fs::remove_all(staging, rollback_error);
        launch_app_and_verify(root);
        return false;
    }

    if (!launch_app_and_verify(root)) {
        log_update(
            root,
            "New portable version exited quickly; rolling back."
        );
        fs::remove_all(root, error);
        fs::rename(backup, root, error);
        if (error) {
            log_update(
                root,
                "Portable rollback failed. Backup: " +
                    path_to_utf8(backup)
            );
        } else {
            launch_app_and_verify(root);
        }
        return false;
    }

    fs::remove_all(backup, error);
    log_update(root, "Portable update completed and relaunched.");
    return true;
}

int run_update_worker(const UpdateCommand& command) {
    std::error_code error;
    const fs::path work = updater_work_dir(command.root);
    fs::create_directories(work, error);
    fs::current_path(work, error);

    log_update(
        command.root,
        "Updater worker started for version " +
            command.version
    );

    if (
        !wait_for_pid_exit(command.wait_pid, 30000) ||
        !wait_for_pid_exit(command.wait_parent_pid, 15000)
    ) {
        log_update(
            command.root,
            "Timed out waiting for Studio processes to exit."
        );
        return 1;
    }

    std::string validation_error;
    if (!validate_update_asset(command, validation_error)) {
        log_update(
            command.root,
            "Update validation failed: " + validation_error
        );
        return 1;
    }

    const bool ok = command.layout == "installed"
        ? apply_installed_update(command)
        : apply_portable_update(command);
    return ok ? 0 : 1;
}

int run_apply_update(
    const fs::path& executable_dir,
    const UpdateCommand& command
) {
    std::error_code error;
    if (
        !fs::equivalent(
            executable_dir,
            command.root,
            error
        ) ||
        error
    ) {
        return 2;
    }

    std::string validation_error;
    if (!validate_update_asset(command, validation_error)) {
        log_update(
            command.root,
            "Apply-update validation failed: " +
                validation_error
        );
        return 2;
    }

    const fs::path current = current_executable_path();
    if (current.empty()) {
        log_update(
            command.root,
            "Cannot determine current executable path."
        );
        return 1;
    }

    const fs::path work = updater_work_dir(command.root);
    fs::create_directories(work, error);
    if (error) {
        log_update(
            command.root,
            "Cannot create updater directory: " +
                error.message()
        );
        return 1;
    }

    std::vector<fs::path> stale_updaters;
    for (const fs::directory_entry& entry :
         fs::directory_iterator(work, error)) {
        const std::wstring name =
            entry.path().filename().wstring();
        if (name.rfind(L"EDA-AI-Fixer-updater-", 0) == 0) {
            stale_updaters.push_back(entry.path());
        }
    }
    for (const fs::path& stale : stale_updaters) {
        std::error_code ignored;
        fs::remove(stale, ignored);
    }

    const std::wstring token =
        std::to_wstring(::GetCurrentProcessId()) + L"-" +
        std::to_wstring(::GetTickCount64());
    const fs::path updater_exe =
        work / (L"EDA-AI-Fixer-updater-" + token + L".exe");
    if (!::CopyFileW(
            current.c_str(),
            updater_exe.c_str(),
            FALSE)) {
        log_update(
            command.root,
            "Cannot copy temporary updater executable."
        );
        return 1;
    }

    const std::vector<std::string> worker_arguments = {
        "--apply-update-worker",
        "--root",
        path_to_utf8(command.root),
        "--asset",
        path_to_utf8(command.asset),
        "--version",
        command.version,
        "--layout",
        command.layout,
        "--size",
        std::to_string(command.size),
        "--sha256",
        command.sha256,
        "--wait-pid",
        std::to_string(command.wait_pid),
        "--wait-parent-pid",
        std::to_string(command.wait_parent_pid),
    };
    if (!launch_hidden_process(
            updater_exe,
            worker_arguments,
            work)) {
        log_update(
            command.root,
            "Cannot start temporary updater process."
        );
        return 1;
    }

    log_update(
        command.root,
        "Temporary updater started for version " +
            command.version
    );
    return 0;
}

#endif

}  // namespace

namespace eda_fixer {

int run_update_command(
    const fs::path& executable_dir,
    const std::vector<std::string>& arguments
) {
#ifdef _WIN32
    UpdateCommand command;
    if (!parse_update_command(arguments, command)) {
        std::cerr << "Invalid update command arguments.\n";
        return 2;
    }
    if (
        !arguments.empty() &&
        arguments.front() == "--apply-update-worker"
    ) {
        return run_update_worker(command);
    }
    return run_apply_update(executable_dir, command);
#else
    (void)executable_dir;
    (void)arguments;
    std::cerr << "Automatic update installation is Windows-only.\n";
    return 1;
#endif
}

}  // namespace eda_fixer
