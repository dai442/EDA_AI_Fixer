#pragma once

#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <string>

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
#include <unistd.h>
#endif

namespace eda_fixer {

inline bool set_process_environment(
    const char* name,
    const char* value) {
#ifdef _WIN32
    return ::_putenv_s(name, value) == 0;
#else
    return ::setenv(name, value, 1) == 0;
#endif
}

inline bool flush_file_durable(
    const std::filesystem::path& path,
    std::string& error) {
#ifdef _WIN32
    const std::wstring wide_path = path.wstring();
    HANDLE handle = ::CreateFileW(
        wide_path.c_str(),
        GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        nullptr,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL,
        nullptr);
    if (handle == INVALID_HANDLE_VALUE) {
        error = "CreateFileW failed: Windows error " +
            std::to_string(static_cast<unsigned long>(::GetLastError()));
        return false;
    }

    const BOOL flushed = ::FlushFileBuffers(handle);
    const DWORD flush_error =
        flushed ? ERROR_SUCCESS : ::GetLastError();
    ::CloseHandle(handle);

    if (!flushed) {
        error = "FlushFileBuffers failed: Windows error " +
            std::to_string(static_cast<unsigned long>(flush_error));
        return false;
    }
    return true;
#else
    const int descriptor = ::open(path.c_str(), O_RDONLY);
    if (descriptor < 0) {
        error = std::string("open failed: ") +
            std::strerror(errno);
        return false;
    }

    const int sync_result = ::fsync(descriptor);
    const int sync_errno = errno;
    ::close(descriptor);

    if (sync_result != 0) {
        error = std::string("fsync failed: ") +
            std::strerror(sync_errno);
        return false;
    }
    return true;
#endif
}

inline bool replace_file_atomic(
    const std::filesystem::path& temporary,
    const std::filesystem::path& target,
    std::string& error) {
#ifdef _WIN32
    if (!::MoveFileExW(
            temporary.wstring().c_str(),
            target.wstring().c_str(),
            MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        error = "MoveFileExW failed: Windows error " +
            std::to_string(static_cast<unsigned long>(::GetLastError()));
        return false;
    }
    return true;
#else
    std::error_code filesystem_error;
    std::filesystem::rename(
        temporary,
        target,
        filesystem_error);
    if (filesystem_error) {
        error = "atomic rename failed: " +
            filesystem_error.message();
        return false;
    }
    return true;
#endif
}

inline bool fsync_parent_directory(
    const std::filesystem::path& parent,
    std::string& error) {
#ifdef _WIN32
    (void)parent;
    (void)error;
    return true;
#else
    if (parent.empty()) {
        return true;
    }

    const int directory =
        ::open(parent.c_str(), O_RDONLY | O_DIRECTORY);
    if (directory < 0) {
        error = std::string("cannot open parent directory: ") +
            std::strerror(errno);
        return false;
    }

    const int sync_result = ::fsync(directory);
    const int sync_errno = errno;
    ::close(directory);

    if (sync_result != 0) {
        error = std::string("directory fsync failed: ") +
            std::strerror(sync_errno);
        return false;
    }
    return true;
#endif
}

}  // namespace eda_fixer
