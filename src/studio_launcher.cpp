#include "eda_cli.hpp"
#include "process_runner.hpp"
#include "studio_updater.hpp"
#include "studio_desktop.hpp"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <cstdio>
#include <filesystem>
#include <iostream>
#include <string>
#include <utility>
#include <vector>

#ifndef EDA_FIXER_VERSION
#define EDA_FIXER_VERSION "0.0.0-dev"
#endif

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <shellapi.h>
#endif

namespace {

namespace fs = std::filesystem;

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

std::string environment_value(const char* name) {
    const std::wstring wide_name =
        eda_fixer::process_detail::utf8_to_wide(name);
    if (wide_name.empty()) {
        return {};
    }
    const DWORD size = ::GetEnvironmentVariableW(
        wide_name.c_str(),
        nullptr,
        0);
    if (size == 0) {
        return {};
    }
    std::wstring value(size, L'\0');
    const DWORD copied = ::GetEnvironmentVariableW(
        wide_name.c_str(),
        value.data(),
        size);
    if (copied == 0) {
        return {};
    }
    value.resize(copied);
    return wide_to_utf8(value);
}
#else
std::string environment_value(const char* name) {
    const char* value = std::getenv(name);
    return value == nullptr ? std::string{} : std::string(value);
}
#endif

std::string path_to_utf8(const fs::path& path) {
    return path.u8string();
}

fs::path path_from_utf8(const std::string& value) {
    return fs::u8path(value);
}

fs::path find_python(const fs::path& root) {
    const std::string override_path =
        environment_value("EDA_FIXER_PYTHON");
    if (!override_path.empty()) {
        return path_from_utf8(override_path);
    }

#ifdef _WIN32
    const std::vector<fs::path> candidates = {
        root / "runtime" / "python" / "python.exe",
        root / "runtime" / "python.exe",
        root / "bin" / "python.exe",
    };
#else
    const std::vector<fs::path> candidates = {
        root / "runtime" / "python" / "bin" / "python3",
        root / "runtime" / "bin" / "python3",
    };
#endif

    for (const fs::path& candidate : candidates) {
        std::error_code error;
        if (fs::is_regular_file(candidate, error) && !error) {
            return candidate;
        }
    }
    return {};
}

fs::path find_web_server(const fs::path& root) {
    const std::string override_path =
        environment_value("EDA_FIXER_WEB_SERVER");
    const std::vector<fs::path> candidates = {
        override_path.empty()
            ? fs::path{}
            : path_from_utf8(override_path),
        root / "web" / "server.py",
    };
    for (const fs::path& candidate : candidates) {
        if (candidate.empty()) {
            continue;
        }
        std::error_code error;
        if (fs::is_regular_file(candidate, error) && !error) {
            return candidate;
        }
    }
    return {};
}

fs::path user_data_root(const fs::path& root) {
    const std::string local_app_data =
        environment_value("LOCALAPPDATA");
    if (!local_app_data.empty()) {
        return path_from_utf8(local_app_data) / "EDA_AI_Fixer";
    }
    return root / "data";
}

fs::path find_cli(const fs::path& root) {
#ifdef _WIN32
    const std::vector<fs::path> candidates = {
        root / "bin" / "eda-fixer.exe",
        root / "build-windows" / "Release" / "eda-fixer.exe",
    };
#else
    const std::vector<fs::path> candidates = {
        root / "bin" / "eda-fixer",
        root / "build" / "eda-fixer",
    };
#endif
    for (const fs::path& candidate : candidates) {
        std::error_code error;
        if (fs::is_regular_file(candidate, error) && !error) {
            return candidate;
        }
    }
    return {};
}

void print_usage() {
    std::cout
        << "EDA AI Fixer\n\n"
        << "Usage:\n"
        << "  EDA-AI-Fixer.exe                    打开 Studio\n"
        << "  EDA-AI-Fixer.exe studio [--port PORT] [--no-browser]\n"
        << "  EDA-AI-Fixer.exe doctor             检查运行包\n"
        << "  EDA-AI-Fixer.exe cli [eda-fixer ...] 转发到命令行工具\n"
        << "  EDA-AI-Fixer.exe <command> ...      直接转发到 eda-fixer\n";
}

bool check_file(
    const char* label,
    const fs::path& path,
    bool& all_ok) {
    std::error_code error;
    const bool exists =
        !path.empty() &&
        fs::is_regular_file(path, error) &&
        !error;
    std::cout << label << ": " << path_to_utf8(path)
              << (exists ? " [OK]" : " [MISSING]") << '\n';
    if (!exists) {
        all_ok = false;
    }
    return exists;
}

int run_doctor(const fs::path& root) {
    bool ok = true;
    const fs::path python = find_python(root);
    const fs::path server = find_web_server(root);

    check_file("Python", python, ok);
    check_file("Studio server", server, ok);
    check_file("CLI", find_cli(root), ok);

#ifdef _WIN32
    const std::string suffix = ".exe";
#else
    const std::string suffix;
#endif

    const std::vector<std::string> required_tools = {
        "context",
        "detect",
        "plan",
        "approve",
        "apply_plan",
        "safe_run",
        "snapshot",
        "fix",
        "run",
        "resume",
        "propose",
        "decide",
    };

    for (const std::string& name : required_tools) {
        check_file(
            name.c_str(),
            root / "bin" / (name + suffix),
            ok);
    }

    const std::string eda_cli = eda_fixer::default_eda_cli();
    std::cout << "EDA CLI: " << eda_cli << '\n';

    return ok ? 0 : 1;
}

int run_studio(
    const fs::path& root,
    std::vector<std::string> arguments) {
    bool open_browser = true;
    std::string port = environment_value("EDA_WEB_PORT");
    if (port.empty()) {
        port = "8787";
    }

    for (std::size_t index = 0; index < arguments.size(); ++index) {
        const std::string& argument = arguments[index];
        if (argument == "--no-browser") {
            open_browser = false;
            continue;
        }
        if (argument == "--port") {
            if (index + 1 >= arguments.size()) {
                std::cerr << "--port requires a value\n";
                return 2;
            }
            port = arguments[++index];
            if (port.empty() ||
                !std::all_of(
                    port.begin(),
                    port.end(),
                    [](unsigned char ch) {
                        return std::isdigit(ch) != 0;
                    })) {
                std::cerr << "invalid port: " << port << '\n';
                return 2;
            }
            try {
                const int numeric_port = std::stoi(port);
                if (numeric_port < 1 || numeric_port > 65535) {
                    std::cerr << "port out of range: " << port << '\n';
                    return 2;
                }
            } catch (const std::exception&) {
                std::cerr << "invalid port: " << port << '\n';
                return 2;
            }
            continue;
        }
        std::cerr << "Unknown studio option: " << argument << '\n';
        return 2;
    }

    const fs::path python = find_python(root);
    const fs::path server = find_web_server(root);
    if (python.empty() || server.empty()) {
        std::cerr
            << "Packaged runtime is incomplete.\n"
            << "Python: " << path_to_utf8(python) << '\n'
            << "Server: " << path_to_utf8(server) << '\n'
            << "Run EDA-AI-Fixer.exe doctor for details.\n";
        return 1;
    }

    const fs::path data_root = user_data_root(root);
    const fs::path runs_root = data_root / "runs";
    std::error_code directory_error;
    fs::create_directories(runs_root, directory_error);
    if (directory_error) {
        std::cerr << "Cannot create runs directory: "
                  << directory_error.message() << '\n';
        return 1;
    }

    if (!eda_fixer::set_environment_variable(
            "EDA_FIXER_PYTHON",
            path_to_utf8(python)) ||
        !eda_fixer::set_environment_variable(
            "EDA_FIXER_BIN_DIR",
            path_to_utf8(root / "bin")) ||
        !eda_fixer::set_environment_variable(
            "EDA_RUNS_ROOT",
            path_to_utf8(runs_root)) ||
        !eda_fixer::set_environment_variable(
            "PYTHONUTF8",
            "1")) {
        std::cerr << "Cannot configure launcher environment.\n";
        return 1;
    }

    std::error_code current_error;
    fs::current_path(root, current_error);

    std::vector<std::string> server_arguments = {
        "-u",
        path_to_utf8(server),
        "--host",
        "127.0.0.1",
        "--port",
        port,
        "--runs-root",
        path_to_utf8(runs_root),
    };
    if (open_browser) {
        server_arguments.push_back("--open-browser");
        server_arguments.push_back("--open-path");
        server_arguments.push_back("/studio?demo=1");
    }

    return eda_fixer::run_process_inherit(
        python,
        server_arguments);
}

int run_cli(
    const fs::path& root,
    const std::vector<std::string>& arguments) {
    const fs::path cli = find_cli(root);
    if (cli.empty()) {
        std::cerr
            << "eda-fixer executable not found.\n"
            << "Run EDA-AI-Fixer.exe doctor for details.\n";
        return 1;
    }
    return eda_fixer::run_process_inherit(cli, arguments);
}

int run_launcher(std::vector<std::string> arguments) {
    const fs::path root = eda_fixer::executable_directory();

    if (
        arguments.size() == 1 &&
        (arguments.front() == "--version" ||
         arguments.front() == "version")
    ) {
        std::cout << EDA_FIXER_VERSION << '\n';
        return 0;
    }

    if (arguments.empty()) {
#ifdef _WIN32
        return eda_fixer::run_desktop_app(root);
#else
        return run_studio(root, {});
#endif
    }

    const std::string& command = arguments.front();
    if (command == "--help" || command == "-h") {
        print_usage();
        return 0;
    }
    if (command == "doctor") {
        return run_doctor(root);
    }

    if (
        command == "--apply-update" ||
        command == "--apply-update-worker"
    ) {
        return eda_fixer::run_update_command(root, arguments);
    }
    if (command == "studio") {
        arguments.erase(arguments.begin());
        return run_studio(root, std::move(arguments));
    }
    if (command == "cli") {
        arguments.erase(arguments.begin());
        return run_cli(root, arguments);
    }
    return run_cli(root, arguments);
}

}  // namespace

#ifdef _WIN32
int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int) {
    int argc = 0;
    wchar_t** argv = ::CommandLineToArgvW(
        ::GetCommandLineW(), &argc);
    std::vector<std::string> arguments;
    if (argv != nullptr) {
        arguments.reserve(
            argc > 1 ? static_cast<std::size_t>(argc - 1) : 0);
        for (int index = 1; index < argc; ++index) {
            arguments.push_back(wide_to_utf8(argv[index]));
        }
        ::LocalFree(argv);
    }

    if (!arguments.empty()) {
        ::AttachConsole(ATTACH_PARENT_PROCESS);
        FILE* reopened = nullptr;
        ::freopen_s(&reopened, "CONOUT$", "w", stdout);
        ::freopen_s(&reopened, "CONOUT$", "w", stderr);
        ::SetConsoleOutputCP(CP_UTF8);
        ::SetConsoleCP(CP_UTF8);
    }
    return run_launcher(std::move(arguments));
}
#else
int main(int argc, char** argv) {
    std::vector<std::string> arguments;
    arguments.reserve(argc > 1 ? static_cast<std::size_t>(argc - 1) : 0);
    for (int index = 1; index < argc; ++index) {
        arguments.emplace_back(argv[index]);
    }
    return run_launcher(std::move(arguments));
}
#endif
