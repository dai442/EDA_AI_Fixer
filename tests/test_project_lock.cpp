#include "project_lock.hpp"

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#ifdef _WIN32
#include <process.h>
inline int test_process_id() {
    return _getpid();
}
inline void test_set_env(const char* name, const char* value, int) {
    _putenv_s(name, value);
}
inline void test_unset_env(const char* name) {
    _putenv_s(name, "");
}
#else
#include <unistd.h>
inline int test_process_id() {
    return static_cast<int>(::getpid());
}
inline void test_set_env(
    const char* name,
    const char* value,
    int overwrite) {
    ::setenv(name, value, overwrite);
}
inline void test_unset_env(const char* name) {
    ::unsetenv(name);
}
#endif

int main() {
  using eda_fixer::ProjectLock;
  using eda_fixer::lock_digest;
  using eda_fixer::project_lock_key;

  if (lock_digest("abc") != "e71fa2190541574b") {
    throw std::runtime_error("FNV-1a digest mismatch");
  }

  const auto root = std::filesystem::temp_directory_path()
      / ("eda_fixer_cpp_lock_" + std::to_string(test_process_id()));
  std::filesystem::remove_all(root);
  std::filesystem::create_directories(root);
  const auto project = root / "board.epro2";
  const auto other = root / "other.epro2";
  const auto eprj3 = root / "board.eprj3";
  {
    std::ofstream(project) << "board";
    std::ofstream(other) << "other";
    std::ofstream(eprj3) << "{}";
  }
  const auto lock_root = root / "locks";

  if (project_lock_key(project) == project_lock_key(other)) {
    throw std::runtime_error("different projects must use different locks");
  }
  if (project_lock_key(project).size() != 16) {
    throw std::runtime_error("project lock key must be 16 hex characters");
  }

  if (project_lock_key(eprj3) != project_lock_key(root)) {
    throw std::runtime_error(".eprj3 index must lock its project directory");
  }
  test_set_env(
      "EDA_FIXER_LOCK_ROOT",
      (root / "custom-locks").string().c_str(),
      1);
  if (eda_fixer::default_project_lock_root() != root / "custom-locks") {
    throw std::runtime_error("default project lock root override failed");
  }
  test_unset_env("EDA_FIXER_LOCK_ROOT");

  test_set_env("EDA_FIXER_PROJECT_LOCK_HELD", "1", 1);
  if (!eda_fixer::project_lock_held_by_ancestor()) {
    throw std::runtime_error("ancestor lock marker was not detected");
  }
  test_unset_env("EDA_FIXER_PROJECT_LOCK_HELD");

  {
    ProjectLock first(
        project,
        lock_root,
        "exclusive",
        "cpp-parent",
        0.0);
    first.acquire();

    bool blocked = false;
    try {
      ProjectLock second(
          project,
          lock_root,
          "exclusive",
          "cpp-child",
          0.05);
      second.acquire();
    } catch (const std::runtime_error&) {
      blocked = true;
    }
    if (!blocked) {
      throw std::runtime_error("exclusive lock must block exclusive lock");
    }

    bool shared_blocked = false;
    try {
      ProjectLock shared(
          project,
          lock_root,
          "shared",
          "cpp-shared",
          0.05);
      shared.acquire();
    } catch (const std::runtime_error&) {
      shared_blocked = true;
    }
    if (!shared_blocked) {
      throw std::runtime_error("exclusive lock must block shared lock");
    }
  }

  {
    ProjectLock shared_a(project, lock_root, "shared", "a", 0.0);
    ProjectLock shared_b(project, lock_root, "shared", "b", 0.0);
    shared_a.acquire();
    shared_b.acquire();
  }

  std::filesystem::remove_all(root);
  std::cout << "project lock C++ tests passed\n";
  return 0;
}
