#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>

#include "approval.hpp"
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
    std::string plan;
    std::string snapshot_root;
    bool apply = false;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  apply-plan --plan APPROVED_JSON --session ID \\\n"
        << "             --project-id ID --schematic NAME --page NAME \\\n"
        << "             --snapshot-root DIR \\\n"
        << "             [--apply] [--cli PATH]\n";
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
            args.apply = true;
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
        } else if (option == "--plan") {
            parsed = read_argument(argc, argv, i, args.plan);
        } else if (option == "--snapshot-root") {
            parsed = read_argument(argc, argv, i, args.snapshot_root);
        } else {
            return fail("Unknown option: " + option);
        }

        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    if (args.session.empty() || args.project_id.empty() ||
        args.schematic.empty() || args.page.empty() ||
        args.plan.empty() || args.snapshot_root.empty()) {
        usage();
        return 2;
    }

    try {
        std::ifstream input(args.plan, std::ios::binary);
        if (!input) {
            return fail("Cannot open approved plan: " + args.plan);
        }
        json plan;
        input >> plan;

        if (!plan.value("ok", false) || !plan.contains("actions") ||
            !plan["actions"].is_array()) {
            return fail("Invalid approved plan");
        }

        json approved_actions = json::array();
        for (const json& action : plan["actions"]) {
            if (action.value("status", std::string{}) != "approved") {
                continue;
            }
            if (!action.contains("approval") ||
                !action["approval"].value("approved", false)) {
                return fail("Approved action has no valid approval record");
            }
            std::string approval_error;
            if (!eda_fixer::validate_approval(
                    action, plan, args.snapshot_root, approval_error)) {
                return fail("Approval rejected: " + approval_error);
            }
            if (action.value("selectedAction", std::string{}) ==
                "set_no_connect") {
                approved_actions.push_back(action);
                continue;
            }
            return fail("Unsupported approved action: " +
                        action.value("selectedAction",
                                     std::string("(missing)")));
        }

        if (approved_actions.empty()) {
            return fail("Plan has no approved executable actions");
        }

        if (!args.apply) {
            std::cout << json({
                             {"ok", true},
                             {"dryRun", true},
                             {"actions", approved_actions},
                         }).dump(2)
                      << '\n';
            return 0;
        }

        json page_request = {
            {"projectId", args.project_id},
            {"schematicName", args.schematic},
            {"pageName", args.page},
        };

        const std::string code =
            "const identity = " + page_request.dump() +
            "; const actions = " + approved_actions.dump() +
            "; const schematics = "
            "await eda.dmt_Schematic.getAllSchematicsInfo(); "
            "const schematic = schematics.find("
            "s => s.name === identity.schematicName); "
            "const page = schematic && schematic.page.find("
            "p => p.name === identity.pageName); "
            "if (!page) return { stage: 'page-not-found' }; "
            "const tabId = await eda.dmt_EditorControl.openDocument("
            "page.uuid); "
            "const ready = tabId ? "
            "await eda.dmt_EditorControl.waitForDocumentReady(tabId) "
            ": false; "
            "if (!ready) return { stage: 'document-not-ready', tabId }; "
            "const beforeConsistent = await "
            "eda.sch_Document.waitForAllDocsConsistent({timeoutMs:60000}); "
            "const beforeDrc = await "
            "eda.sch_Drc.check(true, false, true); "
            "const updates = []; "
            "for (const action of actions) { "
            "  if (action.selectedAction !== 'set_no_connect') { "
            "    updates.push({issueId: action.issueId, ok: false, "
            "error: 'unsupported action'}); continue; "
            "  } "
            "  const pinIds = action.primitiveIds || []; "
            "  if (pinIds.length !== 1) { "
            "    updates.push({issueId: action.issueId, ok: false, "
            "error: 'expected exactly one pin ID'}); continue; "
            "  } "
            "  const pinId = pinIds[0]; "
            "  const separator = pinId.indexOf('-'); "
            "  const componentId = separator > 0 "
            "? pinId.slice(0, separator) : ''; "
            "  if (!componentId) { "
            "    updates.push({issueId: action.issueId, ok: false, "
            "error: 'cannot derive component ID'}); continue; "
            "  } "
            "  const pins = await "
            "eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(componentId); "
            "  const pin = pins && pins.find("
            "p => p.getState_PrimitiveId() === pinId); "
            "  if (!pin) { "
            "    updates.push({issueId: action.issueId, ok: false, "
            "error: 'target pin not found'}); continue; "
            "  } "
            "  const asyncPin = pin.toAsync(); "
            "  asyncPin.setState_NoConnected(true); "
            "  await asyncPin.done(); "
            "  updates.push({issueId: action.issueId, ok: true, pinId}); "
            "} "
            "const afterConsistent = await "
            "eda.sch_Document.waitForAllDocsConsistent({timeoutMs:60000}); "
            "const saved = await eda.sch_Document.save(); "
            "const afterDrc = await "
            "eda.sch_Drc.check(true, false, true); "
            "const persisted = await "
            "eda.sch_SourceDocument.waitForPersistReady({"
            "projectId: identity.projectId, timeoutMs:30000}); "
            "const pinStates = {}; "
            "for (const action of actions) { "
            "  const pinId = action.primitiveIds[0]; "
            "  const componentId = pinId.slice(0, pinId.indexOf('-')); "
            "  const pins = await "
            "eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(componentId); "
            "  const pin = pins && pins.find("
            "p => p.getState_PrimitiveId() === pinId); "
            "  pinStates[pinId] = pin ? pin.getState_NoConnected() : null; "
            "} "
            "return {tabId, beforeConsistent, afterConsistent, "
            "saved, beforeDrc, afterDrc, persisted, updates, pinStates};";

        const eda_fixer::EdaCli cli(args.cli, args.session);
        const auto response = cli.invoke(code);
        if (!response.ok || !response.body.contains("value") ||
            !response.body["value"].is_object()) {
            if (!response.body.is_null()) {
                std::cerr << response.body.dump(2) << '\n';
            } else {
                std::cerr << response.error << '\n' << response.raw << '\n';
            }
            return fail("Plan execution failed");
        }

        const json& result = response.body["value"];
        if (result.value("stage", "") != "") {
            std::cerr << result.dump(2) << '\n';
            return fail("EDA document preparation failed");
        }

        if (!result.contains("persisted") ||
            !result["persisted"].value("ok", false)) {
            std::cerr << result.dump(2) << '\n';
            return fail("EDA persisted write verification failed");
        }
        if (!result.contains("saved") ||
            !result["saved"].is_boolean() ||
            !result["saved"].get<bool>()) {
            std::cerr << result.dump(2) << '\n';
            return fail("EDA document save failed");
        }

        bool all_updated = true;
        if (!result.contains("updates") || !result["updates"].is_array()) {
            all_updated = false;
        } else {
            for (const json& update : result["updates"]) {
                all_updated = all_updated && update.value("ok", false);
            }
        }

        bool all_no_connect = true;
        if (!result.contains("pinStates") ||
            !result["pinStates"].is_object()) {
            all_no_connect = false;
        } else {
            for (const json& action : approved_actions) {
                const std::string pin_id =
                    action["primitiveIds"][0].get<std::string>();
                all_no_connect =
                    all_no_connect &&
                    result["pinStates"].contains(pin_id) &&
                    result["pinStates"][pin_id] == true;
            }
        }

        std::cout << result.dump(2) << '\n';
        if (!all_updated || !all_no_connect) {
            return fail("Post-execution pin verification failed");
        }
        return 0;
    } catch (const std::exception& error) {
        return fail(std::string("Plan execution failed: ") + error.what());
    }
}
