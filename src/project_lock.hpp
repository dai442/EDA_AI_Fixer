#pragma once

#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <fcntl.h>
#include <sys/file.h>
#include <unistd.h>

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
  if (!error &&
      std::filesystem::is_regular_file(resolved, type_error) &&
      !type_error &&
      resolved.extension() == ".eprj3") {
    return resolved.parent_path();
  }
  return error ? project : resolved;
}

inline std::string project_lock_key(
    const std::filesystem::path& project) {
  return lock_digest(normalized_project_path(project).string());
}

inline std::filesystem::path default_project_lock_root() {
  const char* override_path = std::getenv("EDA_FIXER_LOCK_ROOT");
  if (override_path != nullptr && *override_path != '\0') {
    return std::filesystem::path(override_path);
  }
  return std::filesystem::temp_directory_path()
      / ("eda-fixer-locks-" + std::to_string(::getuid()));
}

inline bool project_lock_held_by_ancestor() {
  const char* value = std::getenv("EDA_FIXER_PROJECT_LOCK_HELD");
  return value != nullptr && std::string(value) == "1";
}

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
    if (descriptor_ >= 0) {
      return;
    }
    std::filesystem::create_directories(lock_root_);
    lock_file_ = lock_root_ / (project_lock_key(project_) + ".lock");
    descriptor_ = ::open(
        lock_file_.c_str(),
        O_RDWR | O_CREAT,
        0666);
    if (descriptor_ < 0) {
      throw std::runtime_error(
          "unable to open project lock file: "
          + lock_file_.string());
    }
    const int base_flags =
        mode_ == "shared" ? LOCK_SH : LOCK_EX;
    const auto deadline = std::chrono::steady_clock::now()
        + std::chrono::duration_cast<std::chrono::steady_clock::duration>(
            std::chrono::duration<double>(timeout_seconds_));
    while (true) {
      if (::flock(descriptor_, base_flags | LOCK_NB) == 0) {
        break;
      }
      if (errno != EWOULDBLOCK && errno != EAGAIN) {
        const int error = errno;
        release();
        throw std::runtime_error(
            "project lock failed: errno=" + std::to_string(error));
      }
      if (std::chrono::steady_clock::now() >= deadline) {
        release();
        throw std::runtime_error(
            "project lock busy: " + project_.string());
      }
      std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }

    const std::string metadata =
        "mode=" + mode_
        + "\nowner=" + owner_
        + "\npid=" + std::to_string(::getpid())
        + "\nproject=" + project_.string()
        + "\n";
    if (::ftruncate(descriptor_, 0) != 0) {
      release();
      throw std::runtime_error("unable to truncate project lock metadata");
    }
    if (::lseek(descriptor_, 0, SEEK_SET) < 0) {
      release();
      throw std::runtime_error("unable to seek project lock metadata");
    }
    const auto written = ::write(
        descriptor_,
        metadata.data(),
        metadata.size());
    if (written < 0 ||
        static_cast<std::size_t>(written) != metadata.size()) {
      release();
      throw std::runtime_error("unable to write project lock metadata");
    }
    ::fsync(descriptor_);
  }

  void release() {
    if (descriptor_ < 0) {
      return;
    }
    ::flock(descriptor_, LOCK_UN);
    ::close(descriptor_);
    descriptor_ = -1;
  }

 private:
  std::filesystem::path project_;
  std::filesystem::path lock_root_;
  std::filesystem::path lock_file_;
  std::string mode_;
  std::string owner_;
  double timeout_seconds_ = 0.0;
  int descriptor_ = -1;
};

}  // namespace eda_fixer
