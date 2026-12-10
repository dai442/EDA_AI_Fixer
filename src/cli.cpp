#include <filesystem>
#include <iostream>
#include <map>
#include <string>
#include <vector>

#include <unistd.h>

namespace {

void usage() {
    std::cout
        << "EDA_AI_Fixer\n\n"
        << "Usage:\n"
        << "  eda-fixer context [context options]\n"
        << "  eda-fixer run     [run options]\n"
        << "  eda-fixer fix     [project options]\n"
        << "  eda-fixer resume  [resume options]\n"
        << "  eda-fixer detect  [detect options]\n"
        << "  eda-fixer inspect [inspect options]\n"
        << "  eda-fixer set-value [set_value options]\n"
        << "  eda-fixer rename  [rename options]\n"
        << "  eda-fixer propose [propose options]\n"
        << "  eda-fixer plan    [plan options]\n"
        << "  eda-fixer approve [approve options]\n"
        << "  eda-fixer apply-plan [apply-plan options]\n"
        << "  eda-fixer safe-run [safe-run options]\n"
        << "  eda-fixer snapshot [snapshot command]\n\n"
        << "Run '<command> --help' for command-specific options.\n";
}

std::filesystem::path executable_directory() {
    std::error_code error;
    const std::filesystem::path executable =
        std::filesystem::read_symlink("/proc/self/exe", error);
    if (error) {
        return std::filesystem::current_path();
    }
    return executable.parent_path();
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2 || std::string(argv[1]) == "--help" ||
        std::string(argv[1]) == "-h") {
        usage();
        return argc < 2 ? 2 : 0;
    }

    const std::map<std::string, std::string> commands = {
        {"context", "context"},
        {"run", "run"},
        {"fix", "fix"},
        {"resume", "resume"},
        {"detect", "detect"},
        {"inspect", "inspect"},
        {"set-value", "set_value"},
        {"rename", "rename_designator"},
        {"propose", "propose"},
        {"plan", "plan"},
        {"approve", "approve"},
        {"apply-plan", "apply_plan"},
        {"safe-run", "safe_run"},
        {"snapshot", "snapshot"},
    };

    const std::string command = argv[1];
    const auto it = commands.find(command);
    if (it == commands.end()) {
        std::cerr << "Unknown command: " << command << '\n';
        usage();
        return 2;
    }

    const std::filesystem::path child = executable_directory() / it->second;
    if (!std::filesystem::is_regular_file(child)) {
        std::cerr << "Command binary not found: " << child << '\n';
        return 1;
    }

    std::vector<std::string> storage;
    storage.reserve(static_cast<std::size_t>(argc - 1));
    storage.push_back(child.string());
    for (int i = 2; i < argc; ++i) {
        storage.emplace_back(argv[i]);
    }

    std::vector<char*> child_argv;
    child_argv.reserve(storage.size() + 1);
    for (std::string& argument : storage) {
        child_argv.push_back(argument.data());
    }
    child_argv.push_back(nullptr);

    execv(child.c_str(), child_argv.data());

    std::cerr << "Failed to execute " << child << '\n';
    return 1;
}
