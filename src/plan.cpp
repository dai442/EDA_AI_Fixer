#include <algorithm>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <map>
#include <regex>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

#include "json.hpp"
#include "policy.hpp"

namespace {

using json = nlohmann::json;

struct Arguments {
    std::string input;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  plan --input DETECT_JSON\n\n"
        << "Use --input - to read JSON from stdin.\n";
}

int fail(const std::string& message) {
    std::cerr << message << '\n';
    return 1;
}

json read_input(const std::string& path) {
    if (path == "-") {
        json value;
        std::cin >> value;
        return value;
    }

    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open detection file: " + path);
    }
    json value;
    input >> value;
    return value;
}

std::string plan_status(eda_fixer::RiskLevel level) {
    switch (level) {
        case eda_fixer::RiskLevel::Auto:
            return "ready_for_auto";
        case eda_fixer::RiskLevel::Confirm:
            return "awaiting_approval";
        case eda_fixer::RiskLevel::Suggest:
            return "suggestion_only";
        case eda_fixer::RiskLevel::Refuse:
            return "blocked";
    }
    return "blocked";
}

std::string designator_prefix(const std::string& designator) {
    std::string prefix;
    for (char ch : designator) {
        if ((ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z')) {
            prefix.push_back(ch);
        } else {
            break;
        }
    }
    return prefix;
}

bool valid_designator(const std::string& designator) {
    static const std::regex pattern("^[A-Za-z]+[0-9]+$");
    return std::regex_match(designator, pattern);
}

std::string allocate_designator(const std::string& prefix,
                                std::set<std::string>& used) {
    for (int number = 1; number <= 999999; ++number) {
        const std::string candidate = prefix + std::to_string(number);
        if (used.insert(candidate).second) {
            return candidate;
        }
    }
    throw std::runtime_error("designator space exhausted for prefix " +
                             prefix);
}

json base_action(const json& issue, const std::string& issue_id,
                 const eda_fixer::PolicyDecision& policy) {
    return {
        {"issueId", issue_id},
        {"code", issue.value("code", std::string("UNKNOWN"))},
        {"rule", issue.value("rule", std::string{})},
        {"fingerprint", issue.value("fingerprint", std::string{})},
        {"baseFingerprint",
         issue.value("baseFingerprint", std::string{})},
        {"pcbIndex",
         issue.contains("pcbIndex")
             ? issue["pcbIndex"]
             : json(nullptr)},
        {"pcbName", issue.value("pcbName", std::string{})},
        {"pcbUuid", issue.value("pcbUuid", std::string{})},
        {"pcbScope", issue.value("pcbScope", std::string{})},
        {"severity", issue.value("severity", std::string("warning"))},
        {"message", issue.value("message", std::string{})},
        {"designator", issue.value("designator", std::string{})},
        {"net", issue.value("net", std::string{})},
        {"uniqueId", issue.value("uniqueId", std::string{})},
        {"source", issue.value("source", std::string{})},
        {"confidence", issue.value("confidence", std::string{})},
        {"evidence", issue.value("evidence", json::object())},
        {"objects", issue.value("objects", json::array())},
        {"recommendation",
         issue.value("recommendation", std::string{})},
        {"primitiveIds", issue.value("primitiveIds", json::array())},
        {"riskLevel", eda_fixer::risk_level_name(policy.level)},
        {"status", plan_status(policy.level)},
        {"requiresHumanApproval", policy.requires_human_approval},
        {"autoRepairable", policy.auto_repairable},
        {"allowedActions", policy.allowed_actions},
        {"selectedAction", nullptr},
        {"reason", policy.reason},
    };
}

bool plan_is_ground_net(const std::string& raw_name) {
    std::string name = raw_name;
    std::transform(
        name.begin(), name.end(), name.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::toupper(ch));
        });
    return name == "0V" ||
           name.find("GND") != std::string::npos;
}

bool plan_is_power_net(const std::string& raw_name) {
    std::string name = raw_name;
    std::transform(
        name.begin(), name.end(), name.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::toupper(ch));
        });
    if (name.find("VCC") != std::string::npos ||
        name.find("VDD") != std::string::npos ||
        name.find("VIN") != std::string::npos ||
        name.find("VBAT") != std::string::npos ||
        name.find("VBUS") != std::string::npos) {
        return true;
    }
    static const std::regex voltage_pattern(
        R"(^\+?[0-9]+(\.[0-9]+)?V([0-9]+)?([_].*)?$)");
    static const std::regex compact_voltage_pattern(
        R"(^[0-9]+V[0-9]+([_].*)?$)");
    return std::regex_match(name, voltage_pattern) ||
           std::regex_match(name, compact_voltage_pattern);
}

json build_net_impact(const std::string& net,
                        const json& net_members) {
    json impact = {
        {"net", net},
        {"available", false},
        {"componentCount", 0},
        {"pinCount", 0},
        {"powerPinCount", 0},
        {"groundPinCount", 0},
        {"inputPinCount", 0},
        {"outputPinCount", 0},
        {"unknownPinCount", 0},
        {"netType", "unknown"},
        {"severity", "low"},
        {"requiresWholeNetReview", false},
        {"designators", json::array()},
        {"components", json::array()},
    };
    if (net.empty() || !net_members.is_object() ||
        !net_members.contains(net) ||
        !net_members[net].is_array()) {
        return impact;
    }

    std::map<std::string, json> components;
    std::size_t pin_count = 0;
    std::size_t power_count = 0;
    std::size_t ground_count = 0;
    std::size_t input_count = 0;
    std::size_t output_count = 0;
    std::size_t unknown_count = 0;

    for (const json& pin : net_members[net]) {
        const std::string designator =
            pin.value("designator", std::string{});
        if (designator.empty()) {
            continue;
        }

        std::string pin_type =
            pin.value("pinType", std::string{});
        std::transform(
            pin_type.begin(), pin_type.end(), pin_type.begin(),
            [](unsigned char ch) {
                return static_cast<char>(std::tolower(ch));
            });

        if (pin_type == "power" ||
            pin_type.find("power") != std::string::npos) {
            ++power_count;
        } else if (pin_type == "ground") {
            ++ground_count;
        } else if (pin_type == "output") {
            ++output_count;
        } else if (pin_type == "input" || pin_type == "in") {
            ++input_count;
        } else {
            ++unknown_count;
        }

        ++pin_count;
        auto found = components.find(designator);
        if (found == components.end()) {
            components[designator] = {
                {"designator", designator},
                {"componentName",
                 pin.value("componentName", std::string{})},
                {"pins", json::array()},
            };
            found = components.find(designator);
        }
        found->second["pins"].push_back({
            {"pinNumber", pin.value("pinNumber", std::string{})},
            {"pinType", pin_type},
        });
    }

    json designators = json::array();
    impact["components"] = json::array();
    for (const auto& entry : components) {
        designators.push_back(entry.first);
        impact["components"].push_back(entry.second);
    }

    std::string net_type = "signal";
    if (plan_is_ground_net(net) || ground_count > 0) {
        net_type = "ground";
    } else if (plan_is_power_net(net) || power_count > 0) {
        net_type = "power";
    }

    std::string severity = "low";
    if (net_type == "power" || net_type == "ground" ||
        output_count >= 2) {
        severity = "high";
    } else if (components.size() >= 3) {
        severity = "medium";
    }

    impact["componentCount"] = components.size();
    impact["pinCount"] = pin_count;
    impact["powerPinCount"] = power_count;
    impact["groundPinCount"] = ground_count;
    impact["inputPinCount"] = input_count;
    impact["outputPinCount"] = output_count;
    impact["unknownPinCount"] = unknown_count;
    impact["netType"] = net_type;
    impact["severity"] = severity;
    impact["requiresWholeNetReview"] = components.size() > 1;
    impact["designators"] = designators;
    impact["available"] = true;
    impact["warning"] =
        components.size() > 1
            ? "修改该网络会影响列出的全部元件，必须整体评审"
            : "修改该网络会影响当前元件，执行前需要确认";
    return impact;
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
        if (option == "--input" && i + 1 < argc) {
            args.input = argv[++i];
            continue;
        }
        return fail("Unknown or incomplete option: " + option);
    }

    if (args.input.empty()) {
        usage();
        return 2;
    }

    try {
        const json detection = read_input(args.input);
        if (!detection.value("ok", false) ||
            !detection.contains("issues") ||
            !detection["issues"].is_array()) {
            return fail("Invalid detection document");
        }

        json actions = json::array();
        std::size_t auto_count = 0;
        std::size_t approval_count = 0;
        std::size_t suggestion_count = 0;
        std::size_t blocked_count = 0;
        const json available_nets =
            detection.value("design", json::object())
                .value("nets", json::array());
        const json net_members =
            detection.value("design", json::object())
                .value("netMembers", json::object());

        std::set<std::string> used_designators;
        if (detection.contains("components") &&
            detection["components"].is_array()) {
            for (const json& component : detection["components"]) {
                const std::string designator =
                    component.value("designator", std::string{});
                if (valid_designator(designator)) {
                    used_designators.insert(designator);
                }
            }
        }
        if (detection.contains("projectDesignators") &&
            detection["projectDesignators"].is_array()) {
            for (const json& value :
                 detection["projectDesignators"]) {
                if (!value.is_string()) {
                    continue;
                }
                const std::string designator =
                    value.get<std::string>();
                if (valid_designator(designator)) {
                    used_designators.insert(designator);
                }
            }
        }

        std::size_t index = 0;
        for (const json& issue : detection["issues"]) {
            ++index;
            const std::string code =
                issue.value("code", std::string("UNKNOWN"));
            const eda_fixer::PolicyDecision policy =
                eda_fixer::classify_issue(code);

            switch (policy.level) {
                case eda_fixer::RiskLevel::Auto: {
                    std::vector<std::string> target_ids;
                    if (issue.contains("primitiveIds") &&
                        issue["primitiveIds"].is_array()) {
                        for (const json& value : issue["primitiveIds"]) {
                            if (value.is_string()) {
                                target_ids.push_back(value.get<std::string>());
                            }
                        }
                    }
                    std::sort(target_ids.begin(), target_ids.end());
                    target_ids.erase(
                        std::unique(target_ids.begin(), target_ids.end()),
                        target_ids.end());

                    if (code == "DUPLICATE_DESIGNATOR" &&
                        !target_ids.empty()) {
                        target_ids.erase(target_ids.begin());
                    }
                    if (target_ids.empty()) {
                        json blocked = base_action(
                            issue, "issue-" + std::to_string(index), policy);
                        blocked["status"] = "blocked";
                        blocked["riskLevel"] = "refuse";
                        blocked["allowedActions"] = json::array();
                        blocked["autoRepairable"] = false;
                        blocked["reason"] =
                            "No redundant component could be selected";
                        actions.push_back(std::move(blocked));
                        ++blocked_count;
                        break;
                    }

                    const std::string prefix =
                        designator_prefix(
                            issue.value("designator", std::string{}));
                    if (prefix.empty()) {
                        json blocked = base_action(
                            issue, "issue-" + std::to_string(index), policy);
                        blocked["status"] = "blocked";
                        blocked["riskLevel"] = "refuse";
                        blocked["allowedActions"] = json::array();
                        blocked["autoRepairable"] = false;
                        blocked["reason"] =
                            "Cannot infer a safe designator prefix";
                        actions.push_back(std::move(blocked));
                        ++blocked_count;
                        break;
                    }

                    for (std::size_t target_index = 0;
                         target_index < target_ids.size(); ++target_index) {
                        json action = base_action(
                            issue,
                            "issue-" + std::to_string(index) + "-" +
                                std::to_string(target_index + 1),
                            policy);
                        const std::string proposed =
                            allocate_designator(prefix, used_designators);
                        action["primitiveIds"] =
                            json::array({target_ids[target_index]});
                        action["targetPrimitiveId"] =
                            target_ids[target_index];
                        action["currentDesignator"] =
                            issue.value("designator", std::string{});
                        action["proposedDesignator"] = proposed;
                        action["selectedAction"] = "rename_designator";
                        action["status"] = "ready_for_auto";
                        action["reason"] =
                            "Allocate the smallest unused designator with "
                            "the same prefix";
                        actions.push_back(std::move(action));
                        ++auto_count;
                    }
                    break;
                }
                case eda_fixer::RiskLevel::Confirm: {
                    json action = base_action(
                        issue, "issue-" + std::to_string(index), policy);
                    if (code == "FLOATING_PIN") {
                        action["availableNets"] = available_nets;
                    }
                    actions.push_back(std::move(action));
                    ++approval_count;
                    break;
                }
                case eda_fixer::RiskLevel::Suggest:
                    actions.push_back(base_action(
                        issue, "issue-" + std::to_string(index), policy));
                    ++suggestion_count;
                    break;
                case eda_fixer::RiskLevel::Refuse:
                    actions.push_back(base_action(
                        issue, "issue-" + std::to_string(index), policy));
                    ++blocked_count;
                    break;
            }
        }

        json net_impacts = json::object();
        if (net_members.is_object()) {
            for (auto it = net_members.begin();
                 it != net_members.end(); ++it) {
                net_impacts[it.key()] =
                    build_net_impact(it.key(), net_members);
            }
        }
        for (json& action : actions) {
            const std::string action_net =
                action.value("net", std::string{});
            if (!action_net.empty()) {
                action["impact"] =
                    build_net_impact(action_net, net_members);
            }
        }

        std::map<std::string, std::vector<std::size_t>>
            coordination_groups;
        for (std::size_t action_index = 0;
             action_index < actions.size(); ++action_index) {
            const json& action = actions[action_index];
            const std::string unique_id =
                action.value("uniqueId", std::string{});
            const std::string designator =
                action.value("designator", std::string{});
            if (!unique_id.empty()) {
                coordination_groups["unique:" + unique_id]
                    .push_back(action_index);
            } else if (!designator.empty()) {
                coordination_groups["designator:" + designator]
                    .push_back(action_index);
            }
        }

        json coordination_groups_json = json::array();
        std::size_t coordination_index = 0;
        for (const auto& entry : coordination_groups) {
            if (entry.second.size() < 2) {
                continue;
            }
            ++coordination_index;
            const std::string group_id =
                "group-" + std::to_string(coordination_index);
            json issue_ids = json::array();
            json codes = json::array();
            for (std::size_t action_index : entry.second) {
                issue_ids.push_back(
                    actions[action_index].value(
                        "issueId", std::string{}));
                codes.push_back(
                    actions[action_index].value(
                        "code", std::string{}));
            }
            const std::string reason =
                "Multiple issues target the same component; review the "
                "repairs together before applying a partial plan.";
            for (std::size_t action_index : entry.second) {
                actions[action_index]["coordinationGroupId"] =
                    group_id;
                actions[action_index]["coordinationIssueIds"] =
                    issue_ids;
                actions[action_index]["coordinationReason"] =
                    reason;
            }
            coordination_groups_json.push_back({
                {"groupId", group_id},
                {"key", entry.first},
                {"issueIds", issue_ids},
                {"codes", codes},
                {"reason", reason},
                {"mode", "review_together"},
            });
        }

        std::cout << json({
                         {"ok", true},
                         {"mode", "plan-only"},
                         {"summary",
                          {
                              {"actions", actions.size()},
                              {"readyForAuto", auto_count},
                              {"awaitingApproval", approval_count},
                              {"suggestions", suggestion_count},
                              {"blocked", blocked_count},
                          }},
                         {"actions", actions},
                         {"netImpacts", net_impacts},
                         {"coordinationGroups",
                          coordination_groups_json},
                     }).dump(2)
                  << '\n';
        return 0;
    } catch (const std::exception& error) {
        return fail(std::string("Planning failed: ") + error.what());
    }
}
