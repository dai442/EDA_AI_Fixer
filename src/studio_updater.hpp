#pragma once

#include <filesystem>
#include <string>
#include <vector>

namespace eda_fixer {

int run_update_command(
    const std::filesystem::path& executable_dir,
    const std::vector<std::string>& arguments
);

}  // namespace eda_fixer
