#include <cstdlib>
#include <iostream>
#include <regex>
#include <string>

#include "eda_api.hpp"
#include "json.hpp"

namespace {

using json = nlohmann::json;

struct Arguments {
    std::string cli =
        "/mnt/d/Users/23012/AppData/Local/Programs/lceda-pro/lceda-pro.exe";
    std::string session;
    std::string project_id;
    std::string schematic;
    std::string page;
    std::string designator;
    std::string new_designator;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  rename_designator --session ID --project-id ID \\\n"
        << "                    --schematic NAME --page NAME \\\n"
        << "                    --designator OLD \\\n"
        << "                    --new-designator NEW [--cli PATH]\n"
        << "\n"
        << "rename_designator is a read-only preflight. Use fix/run, "
        << "approve and safe-run to execute approved plans.\n";
}

bool read_argument(int argc, char** argv, int& index,
                   std::string& destination) {
    if (index + 1 >= argc) {
        return false;
    }
    destination = argv[++index];
    return true;
}

int fail(const std::string& message) {
    std::cerr << message << '\n';
    return 1;
}

bool source_ok(const json& response) {
    return response.value("ok", false) && response.contains("value") &&
           response["value"].is_object() &&
           response["value"].value("ok", false);
}

bool valid_designator(const std::string& value) {
    static const std::regex pattern("^[A-Za-z]+[0-9]+$");
    return std::regex_match(value, pattern);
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
        if (option == "--apply") {
            return fail(
                "rename_designator is read-only; use fix/run, approve "
                "and safe-run for deterministic execution");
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
        } else if (option == "--new-designator") {
            parsed = read_argument(argc, argv, i, args.new_designator);
        } else {
            return fail("Unknown option: " + option);
        }

        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    if (args.session.empty() || args.project_id.empty() ||
        args.schematic.empty() || args.page.empty() ||
        args.designator.empty() || args.new_designator.empty()) {
        usage();
        return 2;
    }
    if (!valid_designator(args.new_designator)) {
        return fail("New designator must contain letters followed by digits");
    }
    if (args.designator == args.new_designator) {
        return fail("Old and new designators are identical");
    }

    const json identity = {
        {"projectId", args.project_id},
        {"schematicName", args.schematic},
        {"pageName", args.page},
    };

    const eda_fixer::EdaCli cli(args.cli, args.session);
    const std::string old_designator = json(args.designator).dump();
    const std::string new_designator = json(args.new_designator).dump();

    const std::string preflight_code =
        "const identity = " + identity.dump() +
        "; const current = await eda.sch_SourcePrimitiveComponent.get({"
        "...identity, designator: " +
        old_designator +
        "}); if (!current.ok) return { current }; "
        "const conflict = await eda.sch_SourcePrimitiveComponent.get({"
        "...identity, designator: " +
        new_designator +
        "}); return { current, conflict };";

    const auto preflight = cli.invoke(preflight_code);
    if (!preflight.ok || !preflight.body.contains("value") ||
        !preflight.body["value"].is_object()) {
        return fail("Failed to read the target component");
    }

    const json& state = preflight.body["value"];
    if (!state.contains("current") ||
        !state["current"].value("ok", false)) {
        std::cerr << state.dump(2) << '\n';
        return fail("Source designator was not found");
    }
    if (state.contains("conflict") &&
        state["conflict"].value("ok", false)) {
        return fail("New designator is already in use");
    }

    const json current = state["current"]["value"];
    if (!current.contains("primitiveId") ||
        !current["primitiveId"].is_string()) {
        return fail("Target component has no primitiveId");
    }

    std::cout << json({
                     {"ok", true},
                     {"dryRun", true},
                     {"readOnly", true},
                     {"oldDesignator", args.designator},
                     {"newDesignator", args.new_designator},
                     {"primitiveId", current["primitiveId"]},
                 }).dump(2)
              << '\n';
    return 0;
}
