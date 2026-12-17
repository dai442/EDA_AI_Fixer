#include "project_lock.hpp"

#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <unistd.h>

int main() {
  using eda_fixer::ProjectLock;
  using eda_fixer::lock_digest;
  using eda_fixer::project_lock_key;

  if (lock_digest("abc") != "e71fa2190541574b") {
    throw std::runtime_error("FNV-1a digest mismatch");
  }

  const auto root = std::filesystem::temp_directory_path()
      / ("eda_fixer_cpp_lock_" + std::to_string(::getpid()));
  std::filesystem::remove_all(root);
  std::filesystem::create_directories(root);
  const auto project = root / "board.epro2";
  const auto other = root / "other.epro2";
  {
    std::ofstream(project) << "board";
    std::ofstream(other) << "other";
  }
  const auto lock_root = root / "locks";

  if (project_lock_key(project) == project_lock_key(other)) {
    throw std::runtime_error("different projects must use different locks");
  }
  if (project_lock_key(project).size() != 16) {
    throw std::runtime_error("project lock key must be 16 hex characters");
  }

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
