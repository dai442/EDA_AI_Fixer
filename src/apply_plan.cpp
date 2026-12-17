#include <algorithm>
#include <optional>
#include "project_lock.hpp"
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <map>
#include <regex>
#include <set>
#include <string>

#include "approval.hpp"
#include "eda_api.hpp"
#include "eda_cli.hpp"
#include "json.hpp"
#include "policy.hpp"

namespace {

using json = nlohmann::json;

struct Arguments {
    std::string cli = eda_fixer::default_eda_cli();
    std::string session;
    std::string project_id;
    std::string schematic;
    std::string page;
    std::string project_path;
    std::string plan;
    std::string snapshot_root;
    bool apply = false;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  apply-plan --plan APPROVED_JSON --session ID \\\n"
        << "             --project-id ID --schematic NAME --page NAME [--project-path PATH] \\\n"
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


int base64_value(char ch) {
    if (ch >= 'A' && ch <= 'Z') return ch - 'A';
    if (ch >= 'a' && ch <= 'z') return ch - 'a' + 26;
    if (ch >= '0' && ch <= '9') return ch - '0' + 52;
    if (ch == '+') return 62;
    if (ch == '/') return 63;
    return -1;
}

bool decode_base64(const std::string& input, std::string& output) {
    output.clear();
    output.reserve(input.size() * 3 / 4);
    int value = 0;
    int bits = -8;
    for (char raw : input) {
        const unsigned char ch = static_cast<unsigned char>(raw);
        if (ch == '=') {
            break;
        }
        if (ch == '\r' || ch == '\n' || ch == ' ' || ch == '\t') {
            continue;
        }
        const int digit = base64_value(static_cast<char>(ch));
        if (digit < 0) {
            return false;
        }
        value = (value << 6) | digit;
        bits += 6;
        if (bits >= 0) {
            output.push_back(
                static_cast<char>((value >> bits) & 0xFF));
            bits -= 8;
        }
    }
    return true;
}

bool write_project_archive(
    const std::string& path,
    const std::string& bytes,
    std::string& error) {
    if (bytes.size() < 4 || bytes[0] != 'P' || bytes[1] != 'K') {
        error = "exported project is not an epro2 zip archive";
        return false;
    }
    std::ofstream output(
        path, std::ios::binary | std::ios::trunc);
    if (!output) {
        error = "cannot open project archive for writing: " + path;
        return false;
    }
    output.write(
        bytes.data(), static_cast<std::streamsize>(bytes.size()));
    output.flush();
    if (!output) {
        error = "failed while writing project archive: " + path;
        return false;
    }
    return true;
}

std::map<std::string, std::string> connection_map(const json& rows) {
    std::map<std::string, std::string> result;
    if (!rows.is_array()) {
        return result;
    }
    for (const json& row : rows) {
        const std::string unique_id =
            row.value("uniqueId", std::string{});
        const std::string pin_number =
            row.value("pinNumber", std::string{});
        if (unique_id.empty() || pin_number.empty()) {
            continue;
        }
        result[unique_id + "|" + pin_number] =
            row.value("net", std::string{});
    }
    return result;
}

}  // namespace

int main(int argc, char** argv) {
    Arguments args;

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
        } else if (option == "--project-path") {
            parsed = read_argument(argc, argv, i, args.project_path);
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

    std::optional<eda_fixer::ProjectLock> project_lock;
    if (!args.project_path.empty() &&
        !eda_fixer::project_lock_held_by_ancestor()) {
        project_lock.emplace(
            args.project_path,
            eda_fixer::default_project_lock_root(),
            "exclusive",
            "apply_plan",
            0.0);
        try {
            project_lock->acquire();
        } catch (const std::exception& error) {
            return fail(error.what());
        }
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
            const std::string status =
                action.value("status", std::string{});
            const std::string selected_action =
                action.contains("selectedAction") &&
                        action["selectedAction"].is_string()
                    ? action["selectedAction"].get<std::string>()
                    : std::string{};

            if (status == "ready_for_auto") {
                const eda_fixer::PolicyDecision policy =
                    eda_fixer::classify_issue(
                        action.value("code", std::string("UNKNOWN")));
                if (policy.level != eda_fixer::RiskLevel::Auto ||
                    !action.value("autoRepairable", false)) {
                    return fail("Auto action is not allowed by policy");
                }
                if (selected_action != "rename_designator") {
                    return fail("Unsupported automatic action: " +
                                selected_action);
                }
            } else if (status == "approved") {
                if (!action.contains("approval") ||
                    !action["approval"].value("approved", false)) {
                    return fail(
                        "Approved action has no valid approval record");
                }
                std::string approval_error;
                if (!eda_fixer::validate_approval(
                        action, plan, args.snapshot_root,
                        approval_error)) {
                    return fail("Approval rejected: " + approval_error);
                }
                const eda_fixer::PolicyDecision policy =
                    eda_fixer::classify_issue(
                        action.value("code", std::string("UNKNOWN")));
                if (!eda_fixer::action_is_allowed(policy,
                                                  selected_action)) {
                    return fail("Selected action is not allowed for issue: " +
                                selected_action);
                }
            } else {
                continue;
            }

            if (!eda_fixer::is_executable_action(selected_action)) {
                return fail("Selected action has no executable implementation: " +
                            selected_action);
            }

            if (selected_action == "connect_pin") {
                const std::string target_net =
                    action.value("targetNet", std::string{});
                if (target_net.empty()) {
                    return fail(
                        "Connect-pin action requires a target net");
                }
                if (!action.contains("primitiveIds") ||
                    !action["primitiveIds"].is_array() ||
                    action["primitiveIds"].size() != 1 ||
                    !action["primitiveIds"][0].is_string()) {
                    return fail(
                        "Connect-pin action must target exactly one pin ID");
                }
                approved_actions.push_back(action);
                continue;
            }
            if (selected_action == "set_property") {
                const std::string property =
                    action.value("property", std::string{});
                const std::string property_value =
                    action.value("propertyValue", std::string{});
                if (property != "Value" || property_value.empty()) {
                    return fail(
                        "Set-property action requires property Value "
                        "and a non-empty value");
                }
                if (!action.contains("primitiveIds") ||
                    !action["primitiveIds"].is_array() ||
                    action["primitiveIds"].size() != 1 ||
                    !action["primitiveIds"][0].is_string()) {
                    return fail(
                        "Set-property action must target exactly one component");
                }
                approved_actions.push_back(action);
                continue;
            }
            if (selected_action == "set_no_connect") {
                approved_actions.push_back(action);
                continue;
            }
            if (selected_action == "remove_dangling_wire") {
                if (!action.contains("primitiveIds") ||
                    !action["primitiveIds"].is_array() ||
                    action["primitiveIds"].size() != 1 ||
                    !action["primitiveIds"][0].is_string()) {
                    return fail(
                        "Remove-wire action must target exactly one wire ID");
                }
                approved_actions.push_back(action);
                continue;
            }
            if (selected_action == "rename_designator") {
                static const std::regex designator_pattern(
                    "^[A-Za-z]+[0-9]+$");
                const std::string target =
                    action.value("targetPrimitiveId", std::string{});
                const std::string proposed =
                    action.value("proposedDesignator", std::string{});
                if (target.empty() ||
                    !std::regex_match(proposed, designator_pattern)) {
                    return fail(
                        "Rename action has invalid target or designator");
                }
                approved_actions.push_back(action);
                continue;
            }
            return fail("Unsupported executable action: " +
                        selected_action);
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

        const std::string project_path_for_js =
            args.project_path.empty()
                ? std::string{}
                : eda_fixer::to_windows_path(args.project_path);

        json page_request = {
            {"projectId", args.project_id},
            {"schematicName", args.schematic},
            {"pageName", args.page},
        };

        const std::string code =
            "const projectPath = " +
            json(project_path_for_js).dump() +
            "; const identity = " + page_request.dump() +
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
            "const readConnectivity = async () => { "
            "  const text = await eda.sch_Netlist.getNetlist('JLCEDA'); "
            "  if (!text) return []; "
            "  const data = JSON.parse(text); "
            "  const rows = []; "
            "  const componentMap = data.components || {}; "
            "  for (const [uniqueId, component] of Object.entries(componentMap)) { "
            "    const pinMap = component.pinInfoMap || {}; "
            "    for (const [pinKey, pin] of Object.entries(pinMap)) { "
            "      rows.push({uniqueId, pinNumber: pin.number || pinKey, "
            "        net: pin.net || ''}); "
            "    } "
            "  } "
            "  rows.sort((a, b) => (a.uniqueId + '|' + a.pinNumber) "
            "    .localeCompare(b.uniqueId + '|' + b.pinNumber)); "
            "  return rows; "
            "}; "
            "const beforeNetlist = await readConnectivity(); "
            "const beforeDrc = await "
            "eda.sch_Drc.check(true, false, true); "
            "const updates = []; "
            "const actionTargets = {}; "
            "for (const action of actions) { "
            "  if (action.selectedAction === 'rename_designator') { "
            "    const targetId = action.targetPrimitiveId; "
            "    const proposed = action.proposedDesignator; "
            "    const current = await "
            "eda.sch_SourcePrimitiveComponent.get({"
            "      ...identity, primitiveId: targetId"
            "    }); "
            "    if (!current.ok) { "
            "      updates.push({issueId: action.issueId, ok: false, "
            "error: current.error}); continue; "
            "    } "
            "    const conflict = await "
            "eda.sch_SourcePrimitiveComponent.get({"
            "      ...identity, designator: proposed"
            "    }); "
            "    if (conflict.ok) { "
            "      updates.push({issueId: action.issueId, ok: false, "
            "error: 'proposed designator is occupied'}); continue; "
            "    } "
            "    const updated = await "
            "eda.sch_SourcePrimitiveComponent.update({"
            "      ...identity, primitiveId: targetId, "
            "      designator: proposed"
            "    }); "
            "    actionTargets[action.issueId] = {"
            "      uniqueId: current.value.properties['Unique ID'] || '', "
            "      pinNumber: null"
            "    }; "
            "    updates.push({issueId: action.issueId, ok: updated.ok, "
            "targetId, proposed, error: updated.ok ? null : updated.error}); "
            "    continue; "
            "  } "
            "  if (action.selectedAction === 'set_property') { "
            "    const targetId = action.primitiveIds && "
            "action.primitiveIds[0]; "
            "    const property = action.property; "
            "    const propertyValue = action.propertyValue; "
            "    if (!targetId || property !== 'Value' || !propertyValue) { "
            "      updates.push({issueId: action.issueId, ok: false, "
            "error: 'invalid set_property target or value'}); continue; "
            "    } "
            "    const current = await "
            "eda.sch_SourcePrimitiveComponent.get({"
            "      ...identity, primitiveId: targetId"
            "    }); "
            "    if (!current.ok || !current.value) { "
            "      updates.push({issueId: action.issueId, ok: false, "
            "error: current.error || 'component not found'}); continue; "
            "    } "
            "    const reserved = new Set(['Symbol', 'SymbolName', "
            "'Device', 'DeviceName', 'Devices', 'Footprint', "
            "'FootprintName', 'Footprints', 'Unique ID']); "
            "    const writable = {}; "
            "    for (const [key, value] of Object.entries("
            "current.value.properties || {})) { "
            "      if (!reserved.has(key)) writable[key] = value; "
            "    } "
            "    writable[property] = propertyValue; "
            "    const updated = await "
            "eda.sch_SourcePrimitiveComponent.update({"
            "      ...identity, primitiveId: targetId, properties: writable"
            "    }); "
            "    actionTargets[action.issueId] = {"
            "      uniqueId: current.value.properties['Unique ID'] || '', "
            "      pinNumber: null, property, propertyValue"
            "    }; "
            "    updates.push({issueId: action.issueId, ok: updated.ok, "
            "targetId, property, propertyValue, "
            "error: updated.ok ? null : updated.error}); continue; "
            "  } "
            "  if (action.selectedAction !== 'set_no_connect') { "
            "    if (action.selectedAction === 'remove_dangling_wire') { "
            "      const wireIds = action.primitiveIds || []; "
            "      if (wireIds.length !== 1) { "
            "        updates.push({issueId: action.issueId, ok: false, "
            "error: 'expected exactly one wire ID'}); continue; "
            "      } "
            "      const removed = await "
            "eda.sch_SourcePrimitiveWire.remove({"
            "        ...identity, primitiveId: wireIds[0]"
            "      }); "
            "      updates.push({issueId: action.issueId, ok: removed.ok, "
            "wireId: wireIds[0], error: removed.ok ? null : removed.error}); "
            "      continue; "
            "    } "
            "    if (action.selectedAction === 'connect_pin') { "
            "      const pinIds = action.primitiveIds || []; "
            "      const targetNet = action.targetNet || ''; "
            "      if (pinIds.length !== 1 || !targetNet) { "
            "        updates.push({issueId: action.issueId, ok: false, "
            "error: 'connect_pin requires one pin and a target net'}); "
            "        continue; "
            "      } "
            "      const targetExists = beforeNetlist.some("
            "row => row.net === targetNet); "
            "      if (!targetExists) { "
            "        updates.push({issueId: action.issueId, ok: false, "
            "error: 'target net does not exist'}); continue; "
            "      } "
            "      const pinId = pinIds[0]; "
            "      const separator = pinId.indexOf('-'); "
            "      const componentId = separator > 0 "
            "? pinId.slice(0, separator) : ''; "
            "      if (!componentId) { "
            "        updates.push({issueId: action.issueId, ok: false, "
            "error: 'cannot derive component ID'}); continue; "
            "      } "
            "      const componentDetail = await "
            "eda.sch_SourcePrimitiveComponent.get({"
            "        ...identity, primitiveId: componentId"
            "      }); "
            "      const pinDetail = componentDetail.ok && "
            "componentDetail.value "
            "? componentDetail.value.pins.find("
            "p => p.pinId === pinId) : null; "
            "      if (!componentDetail.ok || !pinDetail) { "
            "        updates.push({issueId: action.issueId, ok: false, "
            "error: 'target pin not found'}); continue; "
            "      } "
            "      const geometry = await eda.sch_SourcePin.getGeometry({"
            "        ...identity, primitiveId: componentId"
            "      }); "
            "      const pinGeometry = geometry.ok && "
            "Array.isArray(geometry.value) "
            "? geometry.value.find(g => g.pinId === pinId) : null; "
            "      if (!pinGeometry) { "
            "        updates.push({issueId: action.issueId, ok: false, "
            "error: 'pin geometry unavailable'}); continue; "
            "      } "
            "      const updatedPin = await "
            "eda.sch_SourcePin.setNoConnect({"
            "        ...identity, primitiveId: componentId, "
            "pinId, noConnect: false"
            "      }); "
            "      if (!updatedPin.ok || !updatedPin.value || "
            "updatedPin.value.noConnect !== false) { "
            "        updates.push({issueId: action.issueId, ok: false, "
            "error: updatedPin.error || "
            "'source No-Connect clear was not applied'}); continue; "
            "      } "
            "      const netLabel = await "
            "eda.sch_SourcePrimitiveAttribute.addNetLabel({"
            "        ...identity, net: targetNet, "
            "x: pinGeometry.x, y: pinGeometry.y, rotation: 0"
            "      }); "
            "      if (!netLabel.ok || !netLabel.value || "
            "netLabel.value.net !== targetNet) { "
            "        updates.push({issueId: action.issueId, ok: false, "
            "error: netLabel.error || "
            "'source net label creation failed'}); continue; "
            "      } "
            "      actionTargets[action.issueId] = {"
            "        uniqueId: "
            "componentDetail.value.properties['Unique ID'], "
            "        pinNumber: pinDetail.pinNumber, "
            "        targetNet"
            "      }; "
            "      updates.push({issueId: action.issueId, ok: true, "
            "pinId, targetNet, "
            "netLabelId: netLabel.value.primitiveId}); "
            "      continue; "
            "    } "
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
            "  const updatedPin = await eda.sch_SourcePin.setNoConnect({"
            "    ...identity, primitiveId: componentId, pinId, noConnect: true"
            "  }); "
            "  if (!updatedPin.ok || !updatedPin.value || "
            "      updatedPin.value.noConnect !== true) { "
            "    updates.push({issueId: action.issueId, ok: false, "
            "error: updatedPin.error || "
            "      'source No-Connect update was not applied'}); "
            "    continue; "
            "  } "
            "  const componentDetail = await "
            "eda.sch_SourcePrimitiveComponent.get({"
            "    ...identity, primitiveId: componentId"
            "  }); "
            "  const pinDetail = componentDetail.ok && componentDetail.value "
            "? componentDetail.value.pins.find(p => p.pinId === pinId) : null; "
            "  actionTargets[action.issueId] = {"
            "    uniqueId: componentDetail.ok && componentDetail.value "
            "? componentDetail.value.properties['Unique ID'] : '', "
            "    pinNumber: pinDetail ? pinDetail.pinNumber : null"
            "  }; "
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
            "const afterNetlist = await readConnectivity(); "
            "const pinStates = {}; "
            "for (const action of actions.filter("
            "a => a.selectedAction === 'set_no_connect')) { "
            "  const pinId = action.primitiveIds && "
            "action.primitiveIds[0]; "
            "  const separator = pinId ? pinId.indexOf('-') : -1; "
            "  if (!pinId || separator <= 0) { "
            "    pinStates[action.issueId] = null; continue; "
            "  } "
            "  const componentId = pinId.slice(0, separator); "
            "  const pins = await "
            "eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(componentId); "
            "  const pin = pins && pins.find("
            "p => p.getState_PrimitiveId() === pinId); "
            "  pinStates[pinId] = pin ? pin.getState_NoConnected() : null; "
            "} "
            "const propertyStates = {}; "
            "for (const action of actions.filter("
            "a => a.selectedAction === 'set_property')) { "
            "  const targetId = action.primitiveIds[0]; "
            "  const current = await "
            "eda.sch_SourcePrimitiveComponent.get({"
            "    ...identity, primitiveId: targetId"
            "  }); "
            "  propertyStates[action.issueId] = {"
            "    primitiveId: targetId, property: action.property, "
            "    value: current.ok && current.value "
            "? current.value.properties[action.property] : null"
            "  }; "
            "} "
            "const designatorStates = {}; "
            "for (const action of actions.filter("
            "a => a.selectedAction === 'rename_designator')) { "
            "  const current = await "
            "eda.sch_SourcePrimitiveComponent.get({"
            "    ...identity, primitiveId: action.targetPrimitiveId"
            "  }); "
            "  designatorStates[action.targetPrimitiveId] = "
            "current.ok && current.value ? current.value.designator : null; "
            "} "
            "const removedStates = {}; "
            "for (const action of actions.filter("
            "a => a.selectedAction === 'remove_dangling_wire')) { "
            "  const wireId = action.primitiveIds[0]; "
            "  removedStates[wireId] = "
            "(await eda.sch_PrimitiveWire.get(wireId)) === undefined; "
            "} "
            "let projectArchiveBase64 = ''; "
            "let projectArchiveError = null; "
            "if (/\\.epro2?$/i.test(projectPath)) { "
            "  try { "
            "    const projectFile = await "
            "eda.sys_FileManager.getProjectFile("
            "      'eda-fixer-project', '', 'epro2'); "
            "    if (!projectFile) { "
            "      projectArchiveError = "
            "        'getProjectFile returned undefined'; "
            "    } else { "
            "      const bytes = new Uint8Array("
            "        await projectFile.arrayBuffer()); "
            "      let binary = ''; "
            "      const chunk = 8192; "
            "      for (let i = 0; i < bytes.length; i += chunk) { "
            "        binary += String.fromCharCode.apply(null, "
            "          bytes.subarray(i, "
            "            Math.min(i + chunk, bytes.length))); "
            "      } "
            "      projectArchiveBase64 = btoa(binary); "
            "    } "
            "  } catch (error) { "
            "    projectArchiveError = "
            "      String(error && error.message || error); "
            "  } "
            "} "
            "return {tabId, beforeConsistent, afterConsistent, "
            "saved, beforeDrc, afterDrc, persisted, updates, "
            "pinStates, propertyStates, designatorStates, removedStates, "
            "beforeNetlist, afterNetlist, actionTargets, "
            "projectArchiveBase64, projectArchiveError};";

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
                if (action.value("selectedAction", std::string{}) !=
                    "set_no_connect") {
                    continue;
                }
                const std::string pin_id =
                    action["primitiveIds"][0].get<std::string>();
                all_no_connect =
                    all_no_connect &&
                    result["pinStates"].contains(pin_id) &&
                    result["pinStates"][pin_id] == true;
            }
        }

        bool all_properties_updated = true;
        bool has_property_update = false;
        for (const json& action : approved_actions) {
            if (action.value("selectedAction", std::string{}) !=
                "set_property") {
                continue;
            }
            has_property_update = true;
            const std::string issue_id =
                action.value("issueId", std::string{});
            const std::string expected =
                action.value("propertyValue", std::string{});
            all_properties_updated =
                all_properties_updated &&
                result.contains("propertyStates") &&
                result["propertyStates"].is_object() &&
                result["propertyStates"].contains(issue_id) &&
                result["propertyStates"][issue_id].value(
                    "value", std::string{}) == expected;
        }
        if (has_property_update &&
            !result.contains("propertyStates")) {
            all_properties_updated = false;
        }

        bool all_renamed = true;
        if (!result.contains("designatorStates") ||
            !result["designatorStates"].is_object()) {
            all_renamed = false;
        } else {
            for (const json& action : approved_actions) {
                if (action.value("selectedAction", std::string{}) !=
                    "rename_designator") {
                    continue;
                }
                const std::string target =
                    action["targetPrimitiveId"].get<std::string>();
                all_renamed =
                    all_renamed &&
                    result["designatorStates"].contains(target) &&
                    result["designatorStates"][target] ==
                        action["proposedDesignator"];
            }
        }

        bool all_removed = true;
        if (!result.contains("removedStates") ||
            !result["removedStates"].is_object()) {
            all_removed = false;
        } else {
            for (const json& action : approved_actions) {
                if (action.value("selectedAction", std::string{}) !=
                    "remove_dangling_wire") {
                    continue;
                }
                const std::string wire_id =
                    action["primitiveIds"][0].get<std::string>();
                all_removed =
                    all_removed &&
                    result["removedStates"].contains(wire_id) &&
                    result["removedStates"][wire_id] == true;
            }
        }

        bool netlist_ok = false;
        json netlist_verification = json::object();
        if (result.contains("beforeNetlist") &&
            result.contains("afterNetlist") &&
            result["beforeNetlist"].is_array() &&
            result["afterNetlist"].is_array()) {
            const auto before =
                connection_map(result["beforeNetlist"]);
            const auto after = connection_map(result["afterNetlist"]);

            std::set<std::string> keys;
            for (const auto& entry : before) {
                keys.insert(entry.first);
            }
            for (const auto& entry : after) {
                keys.insert(entry.first);
            }

            std::map<std::string, std::string> expected_changes;
            if (result.contains("actionTargets") &&
                result["actionTargets"].is_object()) {
                for (const json& action : approved_actions) {
                    const std::string selected_action =
                        action.value("selectedAction", std::string{});
                    if (selected_action != "set_no_connect" &&
                        selected_action != "connect_pin") {
                        continue;
                    }
                    const std::string issue_id =
                        action.value("issueId", std::string{});
                    if (!result["actionTargets"].contains(issue_id)) {
                        continue;
                    }
                    const json& target =
                        result["actionTargets"][issue_id];
                    const std::string unique_id =
                        target.value("uniqueId", std::string{});
                    const std::string pin_number =
                        target.value("pinNumber", std::string{});
                    if (!unique_id.empty() && !pin_number.empty()) {
                        expected_changes[unique_id + "|" + pin_number] =
                            selected_action == "connect_pin"
                                ? target.value("targetNet",
                                               std::string{})
                                : std::string{};
                    }
                }
            }

            json changed = json::array();
            json unexpected = json::array();
            for (const std::string& key : keys) {
                const auto before_it = before.find(key);
                const auto after_it = after.find(key);
                const std::string before_net =
                    before_it == before.end() ? "<missing>"
                                              : before_it->second;
                const std::string after_net =
                    after_it == after.end() ? "<missing>"
                                            : after_it->second;
                if (before_net == after_net) {
                    continue;
                }
                const auto expected_it =
                    expected_changes.find(key);
                json difference = {
                    {"connection", key},
                    {"before", before_net},
                    {"after", after_net},
                    {"allowed",
                     expected_it != expected_changes.end() &&
                         after_net == expected_it->second},
                };
                changed.push_back(difference);
                if (!difference["allowed"].get<bool>()) {
                    unexpected.push_back(std::move(difference));
                }
            }

            json missing_expected = json::array();
            for (const auto& expected : expected_changes) {
                const auto after_it = after.find(expected.first);
                const std::string actual =
                    after_it == after.end() ? "<missing>"
                                            : after_it->second;
                if (actual != expected.second) {
                    missing_expected.push_back({
                        {"connection", expected.first},
                        {"expected", expected.second},
                        {"actual", actual},
                    });
                }
            }

            netlist_ok =
                unexpected.empty() && missing_expected.empty();
            netlist_verification = {
                {"ok", netlist_ok},
                {"changed", !changed.empty()},
                {"changedConnections", changed},
                {"unexpectedDifferences", unexpected},
                {"missingExpectedChanges", missing_expected},
            };
        } else {
            netlist_verification = {
                {"ok", false},
                {"error", "netlist snapshots are missing"},
            };
        }

        bool archive_write_attempted = false;
        bool archive_write_ok = true;
        std::string archive_write_error;
        if (result.contains("projectArchiveBase64") &&
            result["projectArchiveBase64"].is_string()) {
            const std::string encoded =
                result["projectArchiveBase64"].get<std::string>();
            if (!encoded.empty()) {
                archive_write_attempted = true;
                if (args.project_path.empty()) {
                    archive_write_ok = false;
                    archive_write_error = "missing --project-path";
                } else {
                    std::string archive_bytes;
                    if (!decode_base64(encoded, archive_bytes)) {
                        archive_write_ok = false;
                        archive_write_error = "invalid base64 archive";
                    } else if (!write_project_archive(
                                   args.project_path, archive_bytes,
                                   archive_write_error)) {
                        archive_write_ok = false;
                    }
                }
            }
        }
        if (result.contains("projectArchiveError") &&
            result["projectArchiveError"].is_string() &&
            !result["projectArchiveError"].get<std::string>().empty()) {
            archive_write_ok = false;
            archive_write_error =
                result["projectArchiveError"].get<std::string>();
        }

        json final_result = result;
        final_result.erase("projectArchiveBase64");
        json archive_error = nullptr;
        if (!archive_write_error.empty()) {
            archive_error = archive_write_error;
        }
        final_result["projectArchiveWrite"] = {
            {"attempted", archive_write_attempted},
            {"ok", archive_write_ok},
            {"error", archive_error},
        };
        final_result["netlistVerification"] = netlist_verification;
        std::cout << final_result.dump(2) << '\n';
        if (!all_updated || !all_no_connect ||
            !all_properties_updated || !all_renamed ||
            !all_removed || !netlist_ok || !archive_write_ok) {
            return fail("Post-execution pin verification failed");
        }
        return 0;
    } catch (const std::exception& error) {
        return fail(std::string("Plan execution failed: ") + error.what());
    }
}
