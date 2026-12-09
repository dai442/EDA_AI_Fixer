#include <cstdlib>
#include <iostream>
#include <map>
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
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  detect --session ID --project-id ID \\\n"
        << "         --schematic NAME --page NAME [--cli PATH]\n";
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

json issue(const std::string& code, const std::string& severity,
           const std::string& message,
           const std::vector<std::string>& primitive_ids,
           const std::string& designator = {}) {
    return {
        {"code", code},
        {"severity", severity},
        {"message", message},
        {"designator", designator},
        {"primitiveIds", primitive_ids},
    };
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
        } else {
            return fail("Unknown option: " + option);
        }

        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    if (args.session.empty() || args.project_id.empty() ||
        args.schematic.empty() || args.page.empty()) {
        usage();
        return 2;
    }

    const json identity = {
        {"projectId", args.project_id},
        {"schematicName", args.schematic},
        {"pageName", args.page},
    };

    const json query = {
        {"projectId", args.project_id},
        {"schematicName", args.schematic},
        {"pageName", args.page},
        {"region",
         {
             {"minX", -10000000},
             {"minY", -10000000},
             {"maxX", 10000000},
             {"maxY", 10000000},
         }},
        {"types", json::array({"Component"})},
    };

    const std::string code =
        "const identity = " + identity.dump() +
        "; const query = " + query.dump() +
        "; const regionResult = "
        "await eda.sch_Document.getElementsInRegion(query); "
        "if (!regionResult.ok) return { stage: 'region', regionResult }; "
        "const components = []; "
        "for (const element of regionResult.value) { "
        "  if (element.type !== 'Component') continue; "
        "  const detail = await eda.sch_SourcePrimitiveComponent.get({"
        "    ...identity, primitiveId: element.primitiveId"
        "  }); "
        "  const value = detail.ok && detail.value && "
        "detail.value.properties ? detail.value.properties.Value : null; "
        "  components.push({"
        "    primitiveId: element.primitiveId, "
        "    designator: element.designator || "
        "      (detail.ok && detail.value ? detail.value.designator : null), "
        "    value, "
        "    detailOk: detail.ok, "
        "    error: detail.ok ? null : detail.error "
        "  }); "
        "} "
        "return { components };";

    const eda_fixer::EdaCli cli(args.cli, args.session);
    const auto response = cli.invoke(code);

    if (!response.ok || !response.body.contains("value") ||
        !response.body["value"].is_object()) {
        if (!response.body.is_null()) {
            std::cerr << response.body.dump(2) << '\n';
        } else {
            std::cerr << response.error << '\n' << response.raw << '\n';
        }
        return fail("Detection query failed");
    }

    const json& payload = response.body["value"];
    if (payload.value("stage", "") == "region") {
        std::cerr << payload.dump(2) << '\n';
        return fail("Failed to query components in the page region");
    }
    if (!payload.contains("components") ||
        !payload["components"].is_array()) {
        return fail("Detection response has no components");
    }

    std::vector<json> components;
    std::vector<json> issues;
    std::map<std::string, std::vector<std::string>> designators;

    for (const json& item : payload["components"]) {
        std::string primitive_id =
            item.value("primitiveId", std::string{});
        std::string designator =
            item.value("designator", std::string{});
        std::string value =
            item.value("value", std::string{});

        if (primitive_id.empty()) {
            continue;
        }

        components.push_back({
            {"primitiveId", primitive_id},
            {"designator", designator},
            {"value", value},
            {"detailOk", item.value("detailOk", false)},
        });

        if (!item.value("detailOk", false)) {
            issues.push_back(issue(
                "COMPONENT_DETAIL_UNAVAILABLE", "error",
                "Unable to read component details",
                {primitive_id}, designator));
            continue;
        }

        if (designator.empty() ||
            designator.find('?') != std::string::npos) {
            issues.push_back(issue(
                "UNASSIGNED_DESIGNATOR", "error",
                "Component has an empty or unassigned designator",
                {primitive_id}, designator));
        } else {
            designators[designator].push_back(primitive_id);
        }

        if (value.empty()) {
            issues.push_back(issue(
                "MISSING_VALUE", "warning",
                "Component has no Value property",
                {primitive_id}, designator));
        }
    }

    for (const auto& entry : designators) {
        if (entry.second.size() > 1) {
            issues.push_back(issue(
                "DUPLICATE_DESIGNATOR", "error",
                "The same designator is used by multiple components",
                entry.second, entry.first));
        }
    }

    std::cout << json({
                     {"ok", true},
                     {"summary",
                      {
                          {"components", components.size()},
                          {"issues", issues.size()},
                      }},
                     {"issues", issues},
                     {"components", components},
                 }).dump(2)
              << '\n';

    return 0;
}
