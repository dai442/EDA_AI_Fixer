#include <cstdlib>
#include <algorithm>
#include <cctype>
#include <iostream>
#include <map>
#include <regex>
#include <set>
#include <string>
#include <vector>

#include "eda_api.hpp"
#include "drc_fingerprint.hpp"
#include "json.hpp"
#include "policy.hpp"

namespace {

using json = nlohmann::json;

struct Arguments {
    std::string cli =
        "/mnt/d/Users/23012/AppData/Local/Programs/lceda-pro/lceda-pro.exe";
    std::string session;
    std::string project_id;
    std::string schematic;
    std::string page;
    bool skip_drc = false;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  detect --session ID --project-id ID \\\n"
        << "         --schematic NAME --page NAME \\\n"
        << "         [--skip-drc] [--cli PATH]\n";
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

bool is_power_net(const std::string& raw_name) {
    std::string name = raw_name;
    std::transform(name.begin(), name.end(), name.begin(),
                   [](unsigned char ch) {
                       return static_cast<char>(std::toupper(ch));
                   });
    if (name.find("VCC") != std::string::npos ||
        name.find("VDD") != std::string::npos ||
        name.find("VIN") != std::string::npos ||
        name.find("VBAT") != std::string::npos ||
        name.find("VUSB") != std::string::npos) {
        return true;
    }
    static const std::regex voltage_pattern(
        R"(^\+?[0-9]+(\.[0-9]+)?V([0-9]+)?([_].*)?$)");
    static const std::regex compact_voltage_pattern(
        R"(^[0-9]+V[0-9]+([_].*)?$)");
    return std::regex_match(name, voltage_pattern) ||
           std::regex_match(name, compact_voltage_pattern);
}

bool is_ground_net(const std::string& raw_name) {
    std::string name = raw_name;
    std::transform(name.begin(), name.end(), name.begin(),
                   [](unsigned char ch) {
                       return static_cast<char>(std::toupper(ch));
                   });
    return name == "0V" || name.find("GND") != std::string::npos;
}

bool is_capacitor(const std::string& designator,
                  const std::string& device_name) {
    std::string text = designator + " " + device_name;
    std::transform(text.begin(), text.end(), text.begin(),
                   [](unsigned char ch) {
                       return static_cast<char>(std::tolower(ch));
                   });
    return text.find("cap") != std::string::npos ||
           text.find("capacitor") != std::string::npos ||
           (!designator.empty() &&
            (designator[0] == 'C' || designator[0] == 'c'));
}

json string_set_to_json(const std::set<std::string>& values) {
    json result = json::array();
    for (const std::string& value : values) {
        result.push_back(value);
    }
    return result;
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
        if (option == "--skip-drc") {
            args.skip_drc = true;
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

    std::string code =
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
        "} ";

    if (args.skip_drc) {
        code += "return { components };";
    } else {
        code +=
            "const schematics = "
            "await eda.dmt_Schematic.getAllSchematicsInfo(); "
            "const schematic = schematics.find("
            "s => s.name === identity.schematicName); "
            "const page = schematic && schematic.page.find("
            "p => p.name === identity.pageName); "
            "if (!page) return { stage: 'page', components, schematics }; "
            "const tabId = await eda.dmt_EditorControl.openDocument("
            "page.uuid); "
            "const ready = tabId ? "
            "await eda.dmt_EditorControl.waitForDocumentReady(tabId) : false; "
            "const consistent = await "
            "eda.sch_Document.waitForAllDocsConsistent({timeoutMs:60000}); "
            "const items = ready ? "
            "await eda.sch_Drc.check(true, false, true) : []; "
            "const netlistText = ready ? "
            "await eda.sch_Netlist.getNetlist('JLCEDA') : ''; "
            "return { components, drc: {"
            "pageUuid: page.uuid, tabId, ready, consistent, items"
            "}, netlistText };";
    }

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
    if (payload.value("stage", "") == "page") {
        std::cerr << payload.dump(2) << '\n';
        return fail("Failed to locate the target schematic page");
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
            json unavailable = issue(
                "COMPONENT_DETAIL_UNAVAILABLE", "error",
                "Unable to read component details",
                {primitive_id}, designator);
            unavailable["uniqueId"] = unique_id;
            issues.push_back(std::move(unavailable));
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
            json missing_value = issue(
                "MISSING_VALUE", "warning",
                "Component has no Value property",
                {primitive_id}, designator);
            missing_value["fingerprint"] =
                "rule=MISSING_VALUE|primitives=" + primitive_id;
            missing_value["source"] = "component";
            missing_value["uniqueId"] = unique_id;
            issues.push_back(std::move(missing_value));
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

    std::size_t drc_issue_count = 0;
    json drc_report = json::object();
    json fingerprints = json::array();
    if (payload.contains("drc") && payload["drc"].is_object()) {
        drc_report = payload["drc"];
        if (!drc_report.value("ready", false) ||
            !drc_report.contains("consistent") ||
            !drc_report["consistent"].value("ok", false)) {
            issues.push_back(issue(
                "DRC_NOT_READY", "error",
                "The page canvas did not become ready for native DRC",
                {}));
        } else if (drc_report.contains("items") &&
                   drc_report["items"].is_array()) {
            for (const json& drc_item : drc_report["items"]) {
                std::string rule =
                    drc_item.value("rule", std::string("UNKNOWN"));
                std::string severity =
                    drc_item.value("type", std::string("warn")) == "warn"
                        ? "warning"
                        : "error";
                std::string code = rule;

                if (rule == "CHECKFLOATPIN") {
                    code = "FLOATING_PIN";
                } else if (rule == "SHOWDANDLING") {
                    code = "DANGLING_WIRE";
                } else if (rule == "REPEATREFDES") {
                    code = "DUPLICATE_DESIGNATOR";
                } else if (rule == "AUTOREFDES") {
                    code = "UNASSIGNED_DESIGNATOR";
                } else if (rule == "IRRREFDES") {
                    code = "INVALID_DESIGNATOR";
                }

                std::vector<std::string> primitive_ids;
                std::string designator;
                if (drc_item.contains("primitives") &&
                    drc_item["primitives"].is_array()) {
                    for (const json& primitive : drc_item["primitives"]) {
                        std::string id =
                            primitive.value("primitiveId", std::string{});
                        if (!id.empty()) {
                            primitive_ids.push_back(id);
                        }
                        if (designator.empty()) {
                            designator =
                                primitive.value("designator", std::string{});
                        }
                    }
                }

                json native_issue = issue(
                    code, severity,
                    "Native DRC reported rule " + rule,
                    primitive_ids, designator);
                native_issue["source"] = "native-drc";
                native_issue["rule"] = rule;
                native_issue["objects"] =
                    drc_item.value("primitives", json::array());
                const std::string fingerprint =
                    eda_fixer::drc_fingerprint(drc_item);
                native_issue["fingerprint"] = fingerprint;
                if (drc_item.contains("net")) {
                    native_issue["net"] = drc_item["net"];
                }
                issues.push_back(native_issue);
                fingerprints.push_back({
                    {"fingerprint", fingerprint},
                    {"rule", rule},
                    {"type",
                     drc_item.value("type", std::string("warn"))},
                    {"primitiveIds", primitive_ids},
                    {"designator", designator},
                    {"net", drc_item.value("net", std::string{})},
                });
                ++drc_issue_count;
            }
        }
    }
    drc_report["fingerprints"] = fingerprints;

    json design_report = {
        {"available", false},
        {"componentCount", 0},
        {"nets", json::array()},
        {"powerNets", json::array()},
        {"groundNets", json::array()},
        {"decoupledPowerNets", json::array()},
        {"diagnostics", 0},
    };
    std::size_t design_diagnostic_count = 0;
    if (payload.contains("netlistText") &&
        payload["netlistText"].is_string() &&
        !payload["netlistText"].get<std::string>().empty()) {
        try {
            const json netlist =
                json::parse(payload["netlistText"].get<std::string>());
            const json components_map =
                netlist.value("components", json::object());

            std::set<std::string> power_nets;
            std::set<std::string> ground_nets;
            std::set<std::string> decoupled_power_nets;
            std::set<std::string> all_nets;

            for (auto component_it = components_map.begin();
                 component_it != components_map.end(); ++component_it) {
                const std::string unique_id = component_it.key();
                const json& component = component_it.value();
                const json props =
                    component.value("props", json::object());
                const std::string designator =
                    props.value("Designator", std::string{});
                const std::string device_name =
                    props.value("DeviceName", std::string{});
                const json pin_map =
                    component.value("pinInfoMap", json::object());

                std::vector<std::string> pin_nets;
                json pin_evidence = json::array();
                for (auto pin_it = pin_map.begin();
                     pin_it != pin_map.end(); ++pin_it) {
                    const json& pin = pin_it.value();
                    const std::string net =
                        pin.value("net", std::string{});
                    pin_nets.push_back(net);
                    pin_evidence.push_back({
                        {"pinNumber",
                         pin.value("number", pin_it.key())},
                        {"net", net},
                    });
                    if (!net.empty()) {
                        all_nets.insert(net);
                        if (is_ground_net(net)) {
                            ground_nets.insert(net);
                        } else if (is_power_net(net)) {
                            power_nets.insert(net);
                        }
                    }
                }

                const bool has_connected_pin =
                    std::any_of(pin_nets.begin(), pin_nets.end(),
                                [](const std::string& net) {
                                    return !net.empty();
                                });
                if (!pin_nets.empty() && !has_connected_pin) {
                    json isolated = issue(
                        "ISOLATED_COMPONENT", "warning",
                        "All pins of the component are unconnected",
                        {}, designator);
                    isolated["source"] = "netlist";
                    isolated["uniqueId"] = unique_id;
                    isolated["evidence"] = {
                        {"deviceName", device_name},
                        {"pins", pin_evidence},
                    };
                    isolated["confidence"] = "high";
                    issues.push_back(std::move(isolated));
                    ++design_diagnostic_count;
                }

                if (is_capacitor(designator, device_name)) {
                    std::set<std::string> component_nets;
                    for (const std::string& net : pin_nets) {
                        if (!net.empty()) {
                            component_nets.insert(net);
                        }
                    }
                    bool has_power = false;
                    bool has_ground = false;
                    for (const std::string& net : component_nets) {
                        has_power = has_power || is_power_net(net);
                        has_ground = has_ground || is_ground_net(net);
                    }
                    if (has_power && has_ground) {
                        for (const std::string& net : component_nets) {
                            if (is_power_net(net)) {
                                decoupled_power_nets.insert(net);
                            }
                        }
                    }
                }
            }

            for (const std::string& power_net : power_nets) {
                if (decoupled_power_nets.find(power_net) !=
                    decoupled_power_nets.end()) {
                    continue;
                }
                json missing = issue(
                    "MISSING_DECOUPLING", "warning",
                    "No capacitor was found between this power net and a "
                    "ground net",
                    {});
                missing["source"] = "netlist";
                missing["powerNet"] = power_net;
                missing["evidence"] = {
                    {"powerNet", power_net},
                    {"groundNets",
                     string_set_to_json(ground_nets)},
                    {"capacitorBridgingPowerAndGround", false},
                };
                missing["confidence"] = "medium";
                missing["recommendation"] =
                    "Review whether a 100nF local decoupling capacitor is "
                    "required; do not add it automatically";
                issues.push_back(std::move(missing));
                ++design_diagnostic_count;
            }

            design_report = {
                {"available", true},
                {"componentCount", components_map.size()},
                {"nets", string_set_to_json(all_nets)},
                {"powerNets",
                 string_set_to_json(power_nets)},
                {"groundNets",
                 string_set_to_json(ground_nets)},
                {"decoupledPowerNets",
                 string_set_to_json(decoupled_power_nets)},
                {"diagnostics", design_diagnostic_count},
            };
        } catch (const std::exception& error) {
            issues.push_back(issue(
                "NETLIST_DIAGNOSTIC_FAILED", "warning",
                std::string("Unable to parse netlist diagnostics: ") +
                    error.what(),
                {}));
        }
    }

    for (json& item : issues) {
        const eda_fixer::PolicyDecision decision =
            eda_fixer::classify_issue(
                item.value("code", std::string("UNKNOWN")));
        item["policy"] = {
            {"level", eda_fixer::risk_level_name(decision.level)},
            {"autoRepairable", decision.auto_repairable},
            {"requiresHumanApproval", decision.requires_human_approval},
            {"allowedActions", decision.allowed_actions},
            {"reason", decision.reason},
        };
    }

    std::cout << json({
                     {"ok", true},
                     {"summary",
                      {
                          {"components", components.size()},
                          {"issues", issues.size()},
                          {"drcIssues", drc_issue_count},
                          {"designDiagnostics",
                           design_diagnostic_count},
                      }},
                     {"issues", issues},
                     {"components", components},
                     {"drc", drc_report},
                     {"design", design_report},
                 }).dump(2)
              << '\n';

    return 0;
}
