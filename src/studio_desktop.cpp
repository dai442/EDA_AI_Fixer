#include "studio_desktop.hpp"
#include "process_runner.hpp"

#include <algorithm>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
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
#include <objbase.h>
#include <shellapi.h>
#include <wrl.h>
#include <WebView2.h>
#endif

#ifndef EDA_FIXER_VERSION
#define EDA_FIXER_VERSION "0.0.0-dev"
#endif

namespace {

namespace fs = std::filesystem;

#ifdef _WIN32

std::string wide_to_utf8(const std::wstring& value) {
    if (value.empty()) return {};
    const int size = ::WideCharToMultiByte(
        CP_UTF8, 0, value.data(), static_cast<int>(value.size()),
        nullptr, 0, nullptr, nullptr);
    if (size <= 0) return {};
    std::string result(static_cast<std::size_t>(size), '\0');
    ::WideCharToMultiByte(
        CP_UTF8, 0, value.data(), static_cast<int>(value.size()),
        result.data(), size, nullptr, nullptr);
    return result;
}

std::wstring utf8_to_wide(const std::string& value) {
    return eda_fixer::process_detail::utf8_to_wide(value);
}

fs::path path_from_utf8(const std::string& value) {
    return fs::path(utf8_to_wide(value));
}

std::string path_to_utf8(const fs::path& path) {
    return wide_to_utf8(path.wstring());
}

std::string trim_ascii(std::string value) {
    const auto not_space = [](unsigned char ch) {
        return ch != ' ' && ch != '\r' && ch != '\n' && ch != '\t';
    };
    value.erase(value.begin(), std::find_if(value.begin(), value.end(), not_space));
    value.erase(std::find_if(value.rbegin(), value.rend(), not_space).base(), value.end());
    return value;
}

std::string environment_value(const char* name) {
    const std::wstring wide_name = utf8_to_wide(name);
    const DWORD size = ::GetEnvironmentVariableW(wide_name.c_str(), nullptr, 0);
    if (size == 0) return {};
    std::wstring value(size, L'\0');
    const DWORD copied = ::GetEnvironmentVariableW(
        wide_name.c_str(), value.data(), size);
    if (copied == 0) return {};
    value.resize(copied);
    return wide_to_utf8(value);
}

fs::path user_data_root(const fs::path& root) {
    const std::string local = environment_value("LOCALAPPDATA");
    return local.empty()
        ? root / "data"
        : path_from_utf8(local) / "EDA_AI_Fixer";
}

fs::path find_runtime_file(
    const fs::path& root,
    std::initializer_list<const char*> relative_paths
) {
    for (const char* relative : relative_paths) {
        const fs::path candidate = root / path_from_utf8(relative);
        std::error_code error;
        if (fs::is_regular_file(candidate, error) && !error) {
            return candidate;
        }
    }
    return {};
}

std::wstring quote_windows_argument(const std::wstring& argument) {
    if (argument.empty()) return L"\"\"";
    const bool needs_quotes = std::any_of(
        argument.begin(), argument.end(),
        [](wchar_t ch) { return ch == L' ' || ch == L'\t' || ch == L'"'; });
    if (!needs_quotes) return argument;

    std::wstring output;
    output.push_back(L'"');
    std::size_t backslashes = 0;
    for (const wchar_t ch : argument) {
        if (ch == L'\\') {
            ++backslashes;
        } else if (ch == L'"') {
            output.append(backslashes * 2 + 1, L'\\');
            output.push_back(L'"');
            backslashes = 0;
        } else {
            output.append(backslashes, L'\\');
            backslashes = 0;
            output.push_back(ch);
        }
    }
    output.append(backslashes * 2, L'\\');
    output.push_back(L'"');
    return output;
}

bool read_text_file(const fs::path& path, std::string& output) {
    std::ifstream input(path, std::ios::binary);
    if (!input) return false;
    std::ostringstream buffer;
    buffer << input.rdbuf();
    output = trim_ascii(buffer.str());
    return !output.empty();
}

class DesktopApp {
public:
    explicit DesktopApp(fs::path root)
        : root_(std::move(root)),
          data_root_(user_data_root(root_)),
          log_file_(data_root_ / "logs" / "server.log") {}

    ~DesktopApp() {
        ReleaseWebView();
        StopServer();
        if (window_class_registered_) {
            ::UnregisterClassW(kWindowClass, ::GetModuleHandleW(nullptr));
        }
        if (custom_icon_ && icon_ != nullptr) {
            ::DestroyIcon(icon_);
        }
        if (menu_ != nullptr) {
            ::DestroyMenu(menu_);
            menu_ = nullptr;
        }
        if (mutex_ != nullptr) {
            ::CloseHandle(mutex_);
        }
    }

    int Run() {
        mutex_ = ::CreateMutexW(
            nullptr, FALSE, L"Local\\EDA-AI-Fixer-Desktop");
        if (mutex_ == nullptr) return 1;

        if (::GetLastError() == ERROR_ALREADY_EXISTS) {
            HWND existing = ::FindWindowW(kWindowClass, nullptr);
            if (existing != nullptr) {
                ::ShowWindow(existing, SW_RESTORE);
                ::SetForegroundWindow(existing);
            }
            return 0;
        }

        if (!StartServer()) {
            const std::wstring message =
                L"无法启动 EDA AI Fixer 本地服务。\n请查看日志：\n"
                + log_file_.wstring();
            ::MessageBoxW(
                nullptr, message.c_str(), L"EDA AI Fixer",
                MB_OK | MB_ICONERROR);
            return 1;
        }

        if (!CreateMainWindow()) {
            ::MessageBoxW(
                nullptr, L"无法创建 EDA AI Fixer 窗口。",
                L"EDA AI Fixer", MB_OK | MB_ICONERROR);
            return 1;
        }

        InitializeWebView();
        ::SetTimer(hwnd_, kServerTimer, 500, nullptr);

        MSG message{};
        while (::GetMessageW(&message, nullptr, 0, 0) > 0) {
            ::TranslateMessage(&message);
            ::DispatchMessageW(&message);
        }

        ReleaseWebView();
        StopServer();
        return static_cast<int>(message.wParam);
    }

private:
    static constexpr wchar_t kWindowClass[] =
        L"EDAAIFixerDesktopWindow";
    static constexpr UINT_PTR kServerTimer = 1;
    static constexpr UINT kMenuReadOnly = 1001;
    static constexpr UINT kMenuRepair = 1002;
    static constexpr UINT kMenuExit = 1003;

    fs::path root_;
    fs::path data_root_;
    fs::path log_file_;
    fs::path ready_file_;
    std::wstring local_url_;
    std::wstring local_origin_;
    HWND hwnd_ = nullptr;
    HANDLE mutex_ = nullptr;
    HMENU menu_ = nullptr;
    HANDLE server_process_ = nullptr;
    HANDLE job_ = nullptr;
    HICON icon_ = nullptr;
    bool custom_icon_ = false;
    bool window_class_registered_ = false;
    bool closing_ = false;

    Microsoft::WRL::ComPtr<ICoreWebView2Environment> environment_;
    Microsoft::WRL::ComPtr<ICoreWebView2Controller> controller_;
    Microsoft::WRL::ComPtr<ICoreWebView2> webview_;
    EventRegistrationToken navigation_token_{};
    EventRegistrationToken new_window_token_{};
    EventRegistrationToken close_token_{};
    EventRegistrationToken failed_token_{};
    bool navigation_registered_ = false;
    bool new_window_registered_ = false;
    bool close_registered_ = false;
    bool failed_registered_ = false;

    bool StartServer() {
        const fs::path python = find_runtime_file(
            root_, {"runtime/python/python.exe", "runtime/python.exe", "bin/python.exe"});
        const fs::path server = root_ / "web" / "server.py";
        std::error_code error;
        if (python.empty() || !fs::is_regular_file(server, error) || error) {
            return false;
        }

        const fs::path runs_root = data_root_ / "runs";
        fs::create_directories(runs_root, error);
        fs::create_directories(log_file_.parent_path(), error);
        ready_file_ = data_root_ / (
            L"desktop-ready-" + std::to_wstring(::GetCurrentProcessId()) + L".txt");
        fs::remove(ready_file_, error);

        std::wstring command_line = quote_windows_argument(python.wstring());
        const std::vector<std::string> arguments = {
            "-u",
            path_to_utf8(server),
            "--host", "127.0.0.1",
            "--port", "0",
            "--runs-root", path_to_utf8(runs_root),
            "--ready-file", path_to_utf8(ready_file_),
        };
        for (const std::string& argument : arguments) {
            command_line.push_back(L' ');
            command_line += quote_windows_argument(utf8_to_wide(argument));
        }
        std::vector<wchar_t> mutable_command(
            command_line.begin(), command_line.end());
        mutable_command.push_back(L'\0');

        SECURITY_ATTRIBUTES sa{};
        sa.nLength = sizeof(sa);
        sa.bInheritHandle = TRUE;
        HANDLE log_handle = ::CreateFileW(
            log_file_.wstring().c_str(),
            FILE_APPEND_DATA,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            &sa, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
        HANDLE null_input = ::CreateFileW(
            L"NUL", GENERIC_READ,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            &sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);

        STARTUPINFOW startup{};
        startup.cb = sizeof(startup);
        if (log_handle != INVALID_HANDLE_VALUE &&
            null_input != INVALID_HANDLE_VALUE) {
            startup.dwFlags |= STARTF_USESTDHANDLES;
            startup.hStdInput = null_input;
            startup.hStdOutput = log_handle;
            startup.hStdError = log_handle;
        }

        PROCESS_INFORMATION process{};
        const BOOL created = ::CreateProcessW(
            python.wstring().c_str(),
            mutable_command.data(),
            nullptr, nullptr, TRUE, CREATE_NO_WINDOW,
            nullptr, root_.wstring().c_str(), &startup, &process);
        if (log_handle != INVALID_HANDLE_VALUE) ::CloseHandle(log_handle);
        if (null_input != INVALID_HANDLE_VALUE) ::CloseHandle(null_input);
        if (!created) return false;

        server_process_ = process.hProcess;
        ::CloseHandle(process.hThread);

        job_ = ::CreateJobObjectW(nullptr, nullptr);
        if (job_ != nullptr) {
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
            limits.BasicLimitInformation.LimitFlags =
                JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            ::SetInformationJobObject(
                job_, JobObjectExtendedLimitInformation,
                &limits, sizeof(limits));
            if (!::AssignProcessToJobObject(job_, server_process_)) {
                ::CloseHandle(job_);
                job_ = nullptr;
            }
        }

        for (int attempt = 0; attempt < 200; ++attempt) {
            if (::WaitForSingleObject(server_process_, 0) == WAIT_OBJECT_0) {
                return false;
            }
            std::string content;
            if (read_text_file(ready_file_, content)) {
                local_url_ = utf8_to_wide(content);
                const std::size_t studio_pos = local_url_.find(L"/studio");
                local_origin_ = studio_pos == std::wstring::npos
                    ? local_url_
                    : local_url_.substr(0, studio_pos);
                return true;
            }
            ::Sleep(100);
        }
        return false;
    }

    void StopServer() {
        if (job_ != nullptr) {
            ::CloseHandle(job_);
            job_ = nullptr;
        }
        if (server_process_ != nullptr) {
            if (::WaitForSingleObject(server_process_, 2000) != WAIT_OBJECT_0) {
                ::TerminateProcess(server_process_, 0);
                ::WaitForSingleObject(server_process_, 1000);
            }
            ::CloseHandle(server_process_);
            server_process_ = nullptr;
        }
        std::error_code error;
        if (!ready_file_.empty()) fs::remove(ready_file_, error);
    }

    bool CreateMainWindow() {
        const fs::path icon_path = root_ / "assets" / "EDA-AI-Fixer.ico";
        icon_ = static_cast<HICON>(::LoadImageW(
            nullptr, icon_path.wstring().c_str(), IMAGE_ICON, 0, 0,
            LR_LOADFROMFILE | LR_DEFAULTSIZE));
        if (icon_ != nullptr) {
            custom_icon_ = true;
        } else {
            icon_ = ::LoadIconW(nullptr, reinterpret_cast<LPCWSTR>(IDI_APPLICATION));
        }

        WNDCLASSEXW window_class{};
        window_class.cbSize = sizeof(window_class);
        window_class.lpfnWndProc = &DesktopApp::WindowProc;
        window_class.hInstance = ::GetModuleHandleW(nullptr);
        window_class.hCursor = ::LoadCursorW(nullptr, reinterpret_cast<LPCWSTR>(IDC_ARROW));
        window_class.hIcon = icon_;
        window_class.hIconSm = icon_;
        window_class.hbrBackground = static_cast<HBRUSH>(::GetStockObject(WHITE_BRUSH));
        window_class.lpszClassName = kWindowClass;
        if (!::RegisterClassExW(&window_class)) return false;
        window_class_registered_ = true;

        RECT work{};
        ::SystemParametersInfoW(SPI_GETWORKAREA, 0, &work, 0);
        const int width = std::min(1440, static_cast<int>(work.right - work.left));
        const int height = std::min(900, static_cast<int>(work.bottom - work.top));
        const int x = work.left + (work.right - work.left - width) / 2;
        const int y = work.top + (work.bottom - work.top - height) / 2;
        const std::wstring title =
            L"EDA AI Fixer " + utf8_to_wide(EDA_FIXER_VERSION);

        menu_ = ::CreateMenu();
        HMENU feature_menu = ::CreatePopupMenu();
        if (menu_ != nullptr && feature_menu != nullptr) {
            ::AppendMenuW(
                feature_menu, MF_STRING, kMenuReadOnly, L"AI 只读分析");
            ::AppendMenuW(
                feature_menu, MF_STRING, kMenuRepair, L"修复与回滚");
            ::AppendMenuW(
                feature_menu, MF_SEPARATOR, 0, nullptr);
            ::AppendMenuW(
                feature_menu, MF_STRING, kMenuExit, L"退出");
            ::AppendMenuW(
                menu_, MF_POPUP,
                reinterpret_cast<UINT_PTR>(feature_menu), L"功能");
        } else {
            if (feature_menu != nullptr) ::DestroyMenu(feature_menu);
            if (menu_ != nullptr) {
                ::DestroyMenu(menu_);
                menu_ = nullptr;
            }
        }

        hwnd_ = ::CreateWindowExW(
            0, kWindowClass, title.c_str(), WS_OVERLAPPEDWINDOW,
            x, y, width, height, nullptr, menu_, window_class.hInstance, this);
        if (hwnd_ == nullptr) return false;
        ::ShowWindow(hwnd_, SW_SHOW);
        ::UpdateWindow(hwnd_);
        return true;
    }

    void InitializeWebView() {
        LPWSTR runtime_version = nullptr;
        const HRESULT version_hr =
            GetAvailableCoreWebView2BrowserVersionString(
                nullptr, &runtime_version);
        if (FAILED(version_hr) || runtime_version == nullptr) {
            const int choice = ::MessageBoxW(
                hwnd_,
                L"未检测到 Microsoft Edge WebView2 Runtime。\n"
                L"请安装 WebView2 Runtime 后重新打开 EDA AI Fixer。\n"
                L"是否打开下载页面？",
                L"EDA AI Fixer", MB_YESNO | MB_ICONWARNING);
            if (choice == IDYES) {
                ::ShellExecuteW(
                    nullptr, L"open",
                    L"https://go.microsoft.com/fwlink/p/?LinkId=2124703",
                    nullptr, nullptr, SW_SHOWNORMAL);
            }
            ::PostMessageW(hwnd_, WM_CLOSE, 0, 0);
            return;
        }
        ::CoTaskMemFree(runtime_version);

        const fs::path data_folder = data_root_ / "WebView2";
        std::error_code error;
        fs::create_directories(data_folder, error);

        auto environment_handler =
            Microsoft::WRL::Callback<
                ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler>(
                [this](HRESULT result, ICoreWebView2Environment* environment)
                    -> HRESULT {
                    if (FAILED(result) || environment == nullptr) {
                        ShowFatal(L"无法初始化 WebView2 窗口。");
                        return S_OK;
                    }
                    environment_ = environment;
                    auto controller_handler =
                        Microsoft::WRL::Callback<
                            ICoreWebView2CreateCoreWebView2ControllerCompletedHandler>(
                            [this](
                                HRESULT controller_result,
                                ICoreWebView2Controller* controller
                            ) -> HRESULT {
                                if (FAILED(controller_result) || controller == nullptr) {
                                    ShowFatal(L"无法创建应用窗口。");
                                    return S_OK;
                                }
                                controller_ = controller;
                                if (FAILED(controller_->get_CoreWebView2(&webview_)) ||
                                    !webview_) {
                                    ShowFatal(L"无法加载应用界面。");
                                    return S_OK;
                                }
                                ConfigureWebView();
                                ResizeWebView();
                                controller_->put_IsVisible(TRUE);
                                webview_->Navigate(local_url_.c_str());
                                return S_OK;
                            });
                    const HRESULT controller_hr =
                        environment_->CreateCoreWebView2Controller(
                            hwnd_, controller_handler.Get());
                    if (FAILED(controller_hr)) {
                        ShowFatal(L"无法创建应用窗口。");
                    }
                    return S_OK;
                });

        const HRESULT environment_hr =
            CreateCoreWebView2EnvironmentWithOptions(
                nullptr, data_folder.c_str(), nullptr,
                environment_handler.Get());
        if (FAILED(environment_hr)) {
            ShowFatal(L"无法启动 WebView2 窗口。");
        }
    }

    bool IsLocalUrl(const std::wstring& value) const {
        if (local_origin_.empty()) return false;
        return value == local_origin_ ||
               value.rfind(local_origin_ + L"/", 0) == 0;
    }

    void OpenExternalTarget(const std::wstring& target) {
        if (target.rfind(local_origin_, 0) == 0) {
            if (target.find(L"/api/update/release") != std::wstring::npos) {
                ::ShellExecuteW(
                    nullptr, L"open",
                    L"https://github.com/dai442/EDA_AI_Fixer/releases",
                    nullptr, nullptr, SW_SHOWNORMAL);
            }
            return;
        }
        if (target.rfind(L"http://", 0) == 0 ||
            target.rfind(L"https://", 0) == 0) {
            ::ShellExecuteW(
                hwnd_, L"open", target.c_str(),
                nullptr, nullptr, SW_SHOWNORMAL);
        }
    }

    void ConfigureWebView() {
        Microsoft::WRL::ComPtr<ICoreWebView2Settings> settings;
        if (SUCCEEDED(webview_->get_Settings(&settings)) && settings) {
            settings->put_IsStatusBarEnabled(FALSE);
        }

        webview_->add_NavigationStarting(
            Microsoft::WRL::Callback<ICoreWebView2NavigationStartingEventHandler>(
                [this](
                    ICoreWebView2*,
                    ICoreWebView2NavigationStartingEventArgs* args
                ) -> HRESULT {
                    if (args == nullptr) return S_OK;
                    LPWSTR raw = nullptr;
                    args->get_Uri(&raw);
                    const std::wstring target = raw != nullptr ? raw : L"";
                    if (raw != nullptr) ::CoTaskMemFree(raw);
                    if (!IsLocalUrl(target)) {
                        args->put_Cancel(TRUE);
                        OpenExternalTarget(target);
                    }
                    return S_OK;
                }).Get(),
            &navigation_token_);
        navigation_registered_ = true;

        webview_->add_NewWindowRequested(
            Microsoft::WRL::Callback<ICoreWebView2NewWindowRequestedEventHandler>(
                [this](
                    ICoreWebView2*,
                    ICoreWebView2NewWindowRequestedEventArgs* args
                ) -> HRESULT {
                    if (args == nullptr) return S_OK;
                    LPWSTR raw = nullptr;
                    args->get_Uri(&raw);
                    const std::wstring target = raw != nullptr ? raw : L"";
                    if (raw != nullptr) ::CoTaskMemFree(raw);
                    args->put_Handled(TRUE);
                    if (IsLocalUrl(target)) {
                        if (target.find(L"/api/update/release") != std::wstring::npos) {
                            OpenExternalTarget(target);
                        } else if (webview_) {
                            webview_->Navigate(target.c_str());
                        }
                    } else {
                        OpenExternalTarget(target);
                    }
                    return S_OK;
                }).Get(),
            &new_window_token_);
        new_window_registered_ = true;

        webview_->add_WindowCloseRequested(
            Microsoft::WRL::Callback<ICoreWebView2WindowCloseRequestedEventHandler>(
                [this](ICoreWebView2*, IUnknown*) -> HRESULT {
                    ::PostMessageW(hwnd_, WM_CLOSE, 0, 0);
                    return S_OK;
                }).Get(),
            &close_token_);
        close_registered_ = true;

        webview_->add_ProcessFailed(
            Microsoft::WRL::Callback<ICoreWebView2ProcessFailedEventHandler>(
                [this](
                    ICoreWebView2*,
                    ICoreWebView2ProcessFailedEventArgs*
                ) -> HRESULT {
                    ::PostMessageW(hwnd_, WM_CLOSE, 0, 0);
                    return S_OK;
                }).Get(),
            &failed_token_);
        failed_registered_ = true;
    }

    void ReleaseWebView() {
        if (webview_) {
            if (navigation_registered_) {
                webview_->remove_NavigationStarting(navigation_token_);
            }
            if (new_window_registered_) {
                webview_->remove_NewWindowRequested(new_window_token_);
            }
            if (close_registered_) {
                webview_->remove_WindowCloseRequested(close_token_);
            }
            if (failed_registered_) {
                webview_->remove_ProcessFailed(failed_token_);
            }
        }
        webview_.Reset();
        if (controller_) {
            controller_->Close();
            controller_.Reset();
        }
        environment_.Reset();
    }

    void ResizeWebView() {
        if (!controller_ || hwnd_ == nullptr) return;
        RECT bounds{};
        ::GetClientRect(hwnd_, &bounds);
        controller_->put_Bounds(bounds);
    }

    void ShowFatal(const wchar_t* message) {
        ::MessageBoxW(
            hwnd_, message, L"EDA AI Fixer",
            MB_OK | MB_ICONERROR);
        ::PostMessageW(hwnd_, WM_CLOSE, 0, 0);
    }

    void CheckServerExit() {
        if (closing_ || server_process_ == nullptr) return;
        if (::WaitForSingleObject(server_process_, 0) != WAIT_OBJECT_0) return;
        DWORD exit_code = 0;
        ::GetExitCodeProcess(server_process_, &exit_code);
        ::KillTimer(hwnd_, kServerTimer);
        if (exit_code != 0) {
            const std::wstring message =
                L"本地服务已退出，退出码：" + std::to_wstring(exit_code);
            ::MessageBoxW(
                hwnd_, message.c_str(), L"EDA AI Fixer",
                MB_OK | MB_ICONERROR);
        }
        ::PostMessageW(hwnd_, WM_CLOSE, 0, 0);
    }

    void NavigateToLocal(const wchar_t* path) {
        if (webview_ == nullptr) return;
        const std::wstring target = local_origin_ + path;
        webview_->Navigate(target.c_str());
    }

    void HandleMenuCommand(UINT command_id) {
        if (command_id == kMenuReadOnly) {
            NavigateToLocal(L"/studio");
        } else if (command_id == kMenuRepair) {
            NavigateToLocal(L"/");
        } else if (command_id == kMenuExit) {
            ::PostMessageW(hwnd_, WM_CLOSE, 0, 0);
        }
    }

    void CloseWindow() {
        if (closing_) return;
        closing_ = true;
        ::KillTimer(hwnd_, kServerTimer);
        ReleaseWebView();
        StopServer();
        if (hwnd_ != nullptr) ::DestroyWindow(hwnd_);
    }

    static LRESULT CALLBACK WindowProc(
        HWND hwnd, UINT message, WPARAM wParam, LPARAM lParam
    ) {
        DesktopApp* app = nullptr;
        if (message == WM_NCCREATE) {
            const auto* create = reinterpret_cast<const CREATESTRUCTW*>(lParam);
            app = static_cast<DesktopApp*>(create->lpCreateParams);
            ::SetWindowLongPtrW(
                hwnd, GWLP_USERDATA,
                reinterpret_cast<LONG_PTR>(app));
            app->hwnd_ = hwnd;
        } else {
            app = reinterpret_cast<DesktopApp*>(
                ::GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        }

        if (message == WM_GETMINMAXINFO) {
            auto* info = reinterpret_cast<MINMAXINFO*>(lParam);
            info->ptMinTrackSize.x = 1024;
            info->ptMinTrackSize.y = 680;
            return 0;
        }
        if (app != nullptr) {
            switch (message) {
                case WM_SIZE:
                    app->ResizeWebView();
                    return 0;
                case WM_TIMER:
                    if (wParam == kServerTimer) {
                        app->CheckServerExit();
                        return 0;
                    }
                    break;
                case WM_COMMAND:
                    app->HandleMenuCommand(LOWORD(wParam));
                    return 0;
                case WM_CLOSE:
                    app->CloseWindow();
                    return 0;
                case WM_DESTROY:
                    ::PostQuitMessage(0);
                    return 0;
            }
        }
        return ::DefWindowProcW(hwnd, message, wParam, lParam);
    }
};

#endif  // _WIN32

}  // namespace

namespace eda_fixer {

int run_desktop_app(const fs::path& root) {
#ifdef _WIN32
    ::SetProcessDpiAwarenessContext(
        DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    const HRESULT com_result = ::CoInitializeEx(
        nullptr, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE);
    int exit_code = 1;
    try {
        DesktopApp app(root);
        exit_code = app.Run();
    } catch (const std::exception& error) {
        const std::wstring message =
            L"启动 EDA AI Fixer 失败：\n" + utf8_to_wide(error.what());
        ::MessageBoxW(
            nullptr, message.c_str(), L"EDA AI Fixer",
            MB_OK | MB_ICONERROR);
    }
    if (SUCCEEDED(com_result)) ::CoUninitialize();
    return exit_code;
#else
    (void)root;
    std::cerr << "Desktop window is supported on Windows only.\n";
    return 1;
#endif
}

}  // namespace eda_fixer
