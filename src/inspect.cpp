#include <cstdlib>
#include <iostream>
#include <string>

#include "eda_api.hpp"
#include "json.hpp"

namespace {

struct Arguments {
    std::string cli =
        "/mnt/d/Users/23012/AppData/Local/Programs/lceda-pro/lceda-pro.exe";
    std::string session;
    std::string project_id;
    std::string schematic;
    std::string page;
    std::string designator;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  inspect --session ID --project-id ID \\\n"
        << "          --schematic NAME --page NAME --designator REF \\\n"
        << "          [--cli PATH]\n";
}

bool read_argument(int argc, char** argv, int& index,
                   std::string& destination) {
    if (index + 1 >= argc) {
        return false;
    }
    destination = argv[++index];
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    Arguments args;

    if (const char* cli = std::getenv("EDA_CLI")) {
        args.cli = cli;
    }

    for (int i = 1; i < argc; ++i) {
        const std::string option = argv[i];

        if (option == "--help") {
            usage();
            return 0;
        }

        bool parsed = true;
        if (option == "--cli") {
            parsed = read_argument(argc, argv, i, args.cli);
        } else if (option == "--session") {
            parsed = read_argument(argc, argv, i, args.session);
        } else if (option == "--project-id") {
            parsed = read_argument(argc, argv, i, args.project_id);
        } else if (option == "--schematic") {
            parsed = read_argument(argc, argv, i, args.schematic);
        } else if (option == "--page") {
            parsed = read_argument(argc, argv, i, args.page);
        } else if (option == "--designator") {
            parsed = read_argument(argc, argv, i, args.designator);
        } else {
            std::cerr << "Unknown option: " << option << '\n';
            return 2;
        }

        if (!parsed) {
            std::cerr << "Missing value for " << option << '\n';
            return 2;
        }
    }

    if (args.session.empty() || args.project_id.empty() ||
        args.schematic.empty() || args.page.empty() ||
        args.designator.empty()) {
        usage();
        return 2;
    }

    const nlohmann::json options = {
        {"projectId", args.project_id},
        {"schematicName", args.schematic},
        {"pageName", args.page},
        {"designator", args.designator},
    };

    const std::string code =
        "const options = " + options.dump() +
        "; const result = "
        "await eda.sch_SourcePrimitiveComponent.get(options); "
        "return result;";

    eda_fixer::EdaCli cli(args.cli, args.session);
    const auto response = cli.invoke(code);

    if (!response.body.is_null()) {
        std::cout << response.body.dump(2) << '\n';
    } else {
        std::cerr << response.error << '\n';
        if (!response.raw.empty()) {
            std::cerr << response.raw << '\n';
        }
    }

    return response.ok ? 0 : 1;
}