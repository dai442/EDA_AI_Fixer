#include <algorithm>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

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
    std::string value;
    bool dry_run = true;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  set_value --session ID --project-id ID \\\n"
        << "            --schematic NAME --page NAME \\\n"
        << "            --designator REF --value VALUE \\\n"
        << "            [--apply] [--cli PATH]\n";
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

json identity(const Arguments& args) {
    return {
        {"projectId", args.project_id},
        {"schematicName", args.schematic},
        {"pageName", args.page},
    };
}

bool is_source_ok(const json& response) {
    return response.value("ok", false) && response.contains("value") &&
           response["value"].is_object() &&
           response["value"].value("ok", false);
}

void print_cli_error(const eda_fixer::CliResponse& response) {
    std::cerr << response.error << '\n';
    if (!response.raw.empty()) {
        std::cerr << response.raw << '\n';
    }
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
        if (option == "--dry-run") {
            args.dry_run = true;
            continue;
        }
        if (option == "--apply") {
            args.dry_run = false;
            continue;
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
        } else if (option == "--value") {
            parsed = read_argument(argc, argv, i, args.value);
        } else {
            return fail("Unknown option: " + option);
        }

        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    if (args.session.empty() || args.project_id.empty() ||
        args.schematic.empty() || args.page.empty() ||
        args.designator.empty() || args.value.empty()) {
        usage();
        return 2;
    }

    const eda_fixer::EdaCli cli(args.cli, args.session);
    const json target = identity(args);

    json lookup = target;
    lookup["designator"] = args.designator;
    const std::string get_code =
        "const identity = " + lookup.dump() +
        "; const result = "
        "await eda.sch_SourcePrimitiveComponent.get(identity); "
        "return result;";

    const auto before_response = cli.invoke(get_code);
    if (!is_source_ok(before_response.body)) {
        if (before_response.body.is_null()) {
            print_cli_error(before_response);
        } else {
            std::cerr << before_response.body.dump(2) << '\n';
        }
        return fail("Failed to read the target component");
    }

    const json component = before_response.body["value"]["value"];
    if (!component.contains("primitiveId") ||
        !component["primitiveId"].is_string()) {
        return fail("Component response is missing primitiveId");
    }

    const json properties = component.value("properties", json::object());
    if (!properties.is_object()) {
        return fail("Component properties are not an object");
    }

    const std::string before_value =
        properties.value("Value", std::string{});
    if (before_value == args.value) {
        std::cout << json({
            {"ok", true},
            {"changed", false},
            {"designator", args.designator},
            {"value", before_value},
        }).dump(2) << '\n';
        return 0;
    }

    const std::vector<std::string> reserved = {
        "Symbol",      "SymbolName", "Device",    "DeviceName",
        "Devices",     "Footprint",  "FootprintName", "Footprints",
        "Unique ID",
    };

    json writable = json::object();
    for (auto it = properties.begin(); it != properties.end(); ++it) {
        if (std::find(reserved.begin(), reserved.end(), it.key()) ==
            reserved.end()) {
            writable[it.key()] = it.value();
        }
    }
    writable["Value"] = args.value;

    if (args.dry_run) {
        std::cout << json({
            {"ok", true},
            {"changed", false},
            {"dryRun", true},
            {"designator", args.designator},
            {"primitiveId", component["primitiveId"]},
            {"beforeValue", before_value},
            {"afterValue", args.value},
            {"properties", writable},
        }).dump(2) << '\n';
        return 0;
    }

    json update = target;
    update["primitiveId"] = component["primitiveId"];
    update["properties"] = writable;

    const std::string update_code =
        "const request = " + update.dump() +
        "; const updated = "
        "await eda.sch_SourcePrimitiveComponent.update(request); "
        "if (!updated.ok) return { updated }; "
        "const persisted = await eda.sch_SourceDocument.waitForPersistReady({"
        "projectId: request.projectId, timeoutMs: 30000 }); "
        "const after = await eda.sch_SourcePrimitiveComponent.get({"
        "projectId: request.projectId, schematicName: request.schematicName, "
        "pageName: request.pageName, designator: " +
        json(args.designator).dump() +
        "}); "
        "const afterValue = after && after.ok && after.value ? "
        "after.value.properties.Value : null; "
        "return { updated, persisted, afterValue };";

    const auto update_response = cli.invoke(update_code);
    if (!update_response.body.is_null()) {
        std::cout << update_response.body.dump(2) << '\n';
    } else {
        print_cli_error(update_response);
    }

    if (!update_response.ok || !update_response.body.contains("value") ||
        !update_response.body["value"].is_object()) {
        return fail("Update invocation failed");
    }

    const json& result = update_response.body["value"];
    if (!result.contains("updated") ||
        !result["updated"].value("ok", false)) {
        return fail("EDA rejected the component update");
    }
    if (!result.contains("persisted") ||
        !result["persisted"].value("ok", false)) {
        return fail("Component update did not persist");
    }
    if (!result.contains("afterValue") ||
        !result["afterValue"].is_string() ||
        result["afterValue"] != args.value) {
        return fail("Post-update verification failed");
    }

    return 0;
}
