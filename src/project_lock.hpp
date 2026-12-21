#pragma once

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cctype>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <unordered_map>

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
#include <sys/file.h>
#include <unistd.h>
#endif

namespace eda_fixer {

inline std::string lock_digest(const std::string& value) {
    std::uint64_t hash = 14695981039346656037ULL;
    for (unsigned char byte : value) {
        hash ^= byte;
        hash *= 1099511628211ULL;
    }
    static const char* hex = "0123456789abcdef";
    std::string result(16, '0');
    for (int index = 15; index >= 0; --index) {
        result[static_cast<std::size_t>(index)] = hex[hash & 0xF];
        hash >>= 4;
    }
    return result;
}

inline std::filesystem::path normalized_project_path(
    const std::filesystem::path& project) {
    std::error_code error;
    auto resolved = std::filesystem::weakly_canonical(project, error);
    if (error) {
        resolved = std::filesystem::absolute(project, error);
    }

    std::error_code type_error;
    std::string extension = resolved.extension().string();
    std::transform(
        extension.begin(),
        extension.end(),
        extension.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });

    if (!error &&
        std::filesystem::is_regular_file(resolved, type_error) &&
        !type_error &&
        extension == ".eprj3") {
        return resolved.parent_path();
    }
    return error ? project : resolved;
}

inline std::string normalized_lock_identity(
    const std::filesystem::path& project) {
    const auto normalized = normalized_project_path(project);
#ifdef _WIN32
    std::string identity = normalized.lexically_normal().generic_u8string();
    for (char& ch : identity) {
        if (ch >= 'A' && ch <= 'Z') {
            ch = static_cast<char>(ch - 'A' + 'a');
        }
    }
    return identity;
#else
    return normalized.lexically_normal().generic_string();
#endif
}

inline std::string project_lock_key(
    const std::filesystem::path& project) {
    return lock_digest(normalized_lock_identity(project));
}

inline std::filesystem::path default_project_lock_root() {
    const char* override_path = std::getenv("EDA_FIXER_LOCK_ROOT");
    if (override_path != nullptr && *override_path != '\0') {
        return std::filesystem::path(override_path);
    }
#ifdef _WIN32
    return std::filesystem::temp_directory_path() / "eda-fixer-locks";
#else
    return std::filesystem::temp_directory_path() /
        ("eda-fixer-locks-" + std::to_string(::getuid()));
#endif
}

inline bool project_lock_held_by_ancestor() {
    const char* value = std::getenv("EDA_FIXER_PROJECT_LOCK_HELD");
    return value != nullptr && std::string(value) == "1";
}

namespace detail {

inline bool native_lock_is_busy_error(int error) {
#ifdef _WIN32
    return error == ERROR_LOCK_VIOLATION || error == ERROR_IO_PENDING;
#else
    return error == EWOULDBLOCK || error == EAGAIN;
#endif
}

#ifdef _WIN32

constexpr DWORD kProjectLockByteOffset = 0x00100000;

struct ProjectLockRegistryState {
    bool exclusive = false;
    int shared = 0;
};

inline std::mutex& project_lock_registry_mutex() {
    static std::mutex mutex;
    return mutex;
}

inline std::unordered_map<std::string, ProjectLockRegistryState>&
project_lock_registry() {
    static std::unordered_map<std::string, ProjectLockRegistryState> registry;
    return registry;
}

inline std::string native_registry_key(
    const std::filesystem::path& lock_file) {
    std::string key = lock_file.lexically_normal().generic_u8string();
    for (char& ch : key) {
        if (ch >= 'A' && ch <= 'Z') {
            ch = static_cast<char>(ch - 'A' + 'a');
        }
    }
    return key;
}

inline std::intptr_t native_open_lock_file(
    const std::filesystem::path& lock_file,
    int& error_code) {
    const std::wstring wide_path = lock_file.wstring();
    HANDLE handle = ::CreateFileW(
        wide_path.c_str(),
        GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        nullptr,
        OPEN_ALWAYS,
        FILE_ATTRIBUTE_NORMAL,
        nullptr);
    if (handle == INVALID_HANDLE_VALUE) {
        error_code = static_cast<int>(::GetLastError());
        return -1;
    }
    return reinterpret_cast<std::intptr_t>(handle);
}

inline bool native_try_lock(
    std::intptr_t native_handle,
    bool shared,
    int& error_code) {
    HANDLE handle = reinterpret_cast<HANDLE>(native_handle);
    OVERLAPPED overlap{};
    overlap.Offset = kProjectLockByteOffset;
    DWORD flags = LOCKFILE_FAIL_IMMEDIATELY;
    if (!shared) {
        flags |= LOCKFILE_EXCLUSIVE_LOCK;
    }

    if (::LockFileEx(handle, flags, 0, 1, 0, &overlap)) {
        error_code = 0;
        return true;
    }

    error_code = static_cast<int>(::GetLastError());
    return false;
}

inline bool native_write_lock_metadata(
    std::intptr_t native_handle,
    const std::string& metadata,
    int& error_code) {
    HANDLE handle = reinterpret_cast<HANDLE>(native_handle);

    LARGE_INTEGER zero{};
    if (!::SetFilePointerEx(handle, zero, nullptr, FILE_BEGIN)) {
        error_code = static_cast<int>(::GetLastError());
        return false;
    }
    if (!::SetEndOfFile(handle)) {
        error_code = static_cast<int>(::GetLastError());
        return false;
    }

    DWORD written = 0;
    const DWORD length = static_cast<DWORD>(metadata.size());
    if (!::WriteFile(
            handle,
            metadata.data(),
            length,
            &written,
            nullptr) ||
        written != length) {
        error_code = static_cast<int>(::GetLastError());
        return false;
    }

    if (!::FlushFileBuffers(handle)) {
        error_code = static_cast<int>(::GetLastError());
        return false;
    }

    error_code = 0;
    return true;
}

inline void native_unlock_and_close(std::intptr_t native_handle) {
    if (native_handle == -1) {
        return;
    }
    HANDLE handle = reinterpret_cast<HANDLE>(native_handle);
    OVERLAPPED overlap{};
    overlap.Offset = kProjectLockByteOffset;
    ::UnlockFileEx(handle, 0, 1, 0, &overlap);
    ::CloseHandle(handle);
}

inline void native_close_without_unlock(std::intptr_t native_handle) {
    if (native_handle == -1) {
        return;
    }
    ::CloseHandle(reinterpret_cast<HANDLE>(native_handle));
}

#else

inline std::intptr_t native_open_lock_file(
    const std::filesystem::path& lock_file,
    int& error_code) {
    const int descriptor = ::open(
        lock_file.c_str(),
        O_RDWR | O_CREAT,
        0666);
    if (descriptor < 0) {
        error_code = errno;
        return -1;
    }
    error_code = 0;
    return static_cast<std::intptr_t>(descriptor);
}

inline bool native_try_lock(
    std::intptr_t native_handle,
    bool shared,
    int& error_code) {
    const int descriptor = static_cast<int>(native_handle);
    const int base_flags = shared ? LOCK_SH : LOCK_EX;
    if (::flock(descriptor, base_flags | LOCK_NB) == 0) {
        error_code = 0;
        return true;
    }
    error_code = errno;
    return false;
}

inline bool native_write_lock_metadata(
    std::intptr_t native_handle,
    const std::string& metadata,
    int& error_code) {
    const int descriptor = static_cast<int>(native_handle);

    if (::ftruncate(descriptor, 0) != 0) {
        error_code = errno;
        return false;
    }
    if (::lseek(descriptor, 0, SEEK_SET) < 0) {
        error_code = errno;
        return false;
    }

    const auto written = ::write(
        descriptor,
        metadata.data(),
        metadata.size());
    if (written < 0 ||
        static_cast<std::size_t>(written) != metadata.size()) {
        error_code = errno;
        return false;
    }

    if (::fsync(descriptor) != 0) {
        error_code = errno;
        return false;
    }

    error_code = 0;
    return true;
}

inline void native_unlock_and_close(std::intptr_t native_handle) {
    if (native_handle == -1) {
        return;
    }
    const int descriptor = static_cast<int>(native_handle);
    ::flock(descriptor, LOCK_UN);
    ::close(descriptor);
}

inline void native_close_without_unlock(std::intptr_t native_handle) {
    if (native_handle == -1) {
        return;
    }
    ::close(static_cast<int>(native_handle));
}

#endif

}  // namespace detail

class ProjectLock {
public:
    ProjectLock(
        const std::filesystem::path& project,
        const std::filesystem::path& lock_root,
        const std::string& mode = "exclusive",
        const std::string& owner = "",
        double timeout_seconds = 0.0)
        : project_(normalized_project_path(project)),
          lock_root_(lock_root),
          mode_(mode),
          owner_(owner),
          timeout_seconds_(timeout_seconds) {
        if (mode_ != "shared" && mode_ != "exclusive") {
            throw std::invalid_argument(
                "project lock mode must be shared or exclusive");
        }
    }

    ProjectLock(const ProjectLock&) = delete;
    ProjectLock& operator=(const ProjectLock&) = delete;

    ~ProjectLock() { release(); }

    void acquire() {
        if (native_handle_ != -1) {
            return;
        }

        std::filesystem::create_directories(lock_root_);
        lock_file_ = lock_root_ / (project_lock_key(project_) + ".lock");

        int open_error = 0;
        native_handle_ = detail::native_open_lock_file(lock_file_, open_error);
        if (native_handle_ == -1) {
            throw std::runtime_error(
                "unable to open project lock file: " +
                lock_file_.string() +
                " (error=" + std::to_string(open_error) + ")");
        }

        const bool shared = mode_ == "shared";
        const auto deadline = std::chrono::steady_clock::now() +
            std::chrono::duration_cast<std::chrono::steady_clock::duration>(
                std::chrono::duration<double>(timeout_seconds_));

        while (true) {
            bool acquired = false;
            int lock_error = 0;

#ifdef _WIN32
            {
                std::lock_guard<std::mutex> guard(
                    detail::project_lock_registry_mutex());
                auto& registry = detail::project_lock_registry();
                registry_key_ = detail::native_registry_key(lock_file_);
                auto found = registry.find(registry_key_);

                bool compatible = true;
                if (found != registry.end()) {
                    if (shared) {
                        compatible = !found->second.exclusive;
                    } else {
                        compatible = !found->second.exclusive &&
                            found->second.shared == 0;
                    }
                }

                if (compatible &&
                    detail::native_try_lock(
                        native_handle_,
                        shared,
                        lock_error)) {
                    auto& state = registry[registry_key_];
                    if (shared) {
                        ++state.shared;
                    } else {
                        state.exclusive = true;
                    }
                    registry_registered_ = true;
                    acquired = true;
                }
            }
#else
            acquired = detail::native_try_lock(
                native_handle_,
                shared,
                lock_error);
#endif

            if (acquired) {
                break;
            }

            if (lock_error != 0 &&
                !detail::native_lock_is_busy_error(lock_error)) {
                detail::native_close_without_unlock(native_handle_);
                native_handle_ = -1;
                throw std::runtime_error(
                    "project lock failed: error=" +
                    std::to_string(lock_error));
            }

            if (std::chrono::steady_clock::now() >= deadline) {
                release();
                throw std::runtime_error(
                    "project lock busy: " + project_.string());
            }

            std::this_thread::sleep_for(std::chrono::milliseconds(50));
        }

        const std::string metadata =
            "mode=" + mode_ +
            "\nowner=" + owner_ +
            "\npid=" +
#ifdef _WIN32
            std::to_string(static_cast<unsigned long>(::GetCurrentProcessId())) +
#else
            std::to_string(static_cast<unsigned long>(::getpid())) +
#endif
            "\nproject=" + project_.string() +
            "\n";

        int write_error = 0;
        if (!detail::native_write_lock_metadata(
                native_handle_,
                metadata,
                write_error)) {
#ifdef _WIN32
            if (!shared) {
                release();
                throw std::runtime_error(
                    "unable to write project lock metadata: error=" +
                    std::to_string(write_error));
            }
#else
            release();
            throw std::runtime_error(
                "unable to write project lock metadata: error=" +
                std::to_string(write_error));
#endif
        }
    }

    void release() {
        if (native_handle_ == -1) {
            return;
        }

        detail::native_unlock_and_close(native_handle_);
        native_handle_ = -1;

#ifdef _WIN32
        if (registry_registered_) {
            std::lock_guard<std::mutex> guard(
                detail::project_lock_registry_mutex());
            auto& registry = detail::project_lock_registry();
            auto found = registry.find(registry_key_);
            if (found != registry.end()) {
                if (mode_ == "shared") {
                    if (found->second.shared > 0) {
                        --found->second.shared;
                    }
                } else {
                    found->second.exclusive = false;
                }

                if (!found->second.exclusive &&
                    found->second.shared == 0) {
                    registry.erase(found);
                }
            }
        }
        registry_registered_ = false;
#endif
    }

private:
    std::filesystem::path project_;
    std::filesystem::path lock_root_;
    std::filesystem::path lock_file_;
    std::string mode_;
    std::string owner_;
    double timeout_seconds_ = 0.0;
    std::intptr_t native_handle_ = -1;
    std::string registry_key_;
    bool registry_registered_ = false;
};

}  // namespace eda_fixer
