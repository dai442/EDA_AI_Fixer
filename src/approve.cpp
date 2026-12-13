#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <random>
#include <sstream>
#include <string>

#include "approval.hpp"
#include "json.hpp"
#include "policy.hpp"

namespace {

using json = nlohmann::json;

struct Arguments {
    std::string input;
    std::string output;
    std::string issue_id;
    std::string action;
    std::string target_net;
    std::string property;
    std::string value;
    std::string selection_source;
    std::string note;
    std::string snapshot_root;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  approve --input PLAN_JSON --issue-id ID \\\n"
        << "          --action ACTION --output APPROVED_JSON \\\n"
        << "          --snapshot-root DIR [--target-net NET] \\\n"
        << "          [--property NAME --value VALUE] \\\n"
        << "          [--selection-source TEXT] \\\n"
        << "          [--note TEXT]\n";
}

int fail(const std::string& message) {
    std::cerr << message << '\n';
    return 1;
}

std::string approval_id() {
    const auto now = std::chrono::system_clock::now()
                         .time_since_epoch()
                         .count();
    std::random_device random;
    std::mt19937_64 generator(random());
    const std::uint64_t nonce = generator();

    std::ostringstream output;
    output << std::hex << now << '-' << nonce;
    return output.str();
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

        if (i + 1 >= argc) {
            return fail("Missing value for " + option);
        }

        const std::string value = argv[++i];
        if (option == "--input") {
            args.input = value;
        } else if (option == "--output") {
            args.output = value;
        } else if (option == "--issue-id") {
            args.issue_id = value;
        } else if (option == "--action") {
            args.action = value;
        } else if (option == "--target-net") {
            args.target_net = value;
        } else if (option == "--property") {
            args.property = value;
        } else if (option == "--value") {
            args.value = value;
        } else if (option == "--selection-source") {
            args.selection_source = value;
        } else if (option == "--note") {
            args.note = value;
        } else if (option == "--snapshot-root") {
            args.snapshot_root = value;
        } else {
            return fail("Unknown option: " + option);
        }
    }

    if (args.input.empty() || args.output.empty() ||
        args.issue_id.empty() || args.action.empty() ||
        args.snapshot_root.empty()) {
        usage();
        return 2;
    }

    try {
        std::ifstream input(args.input, std::ios::binary);
        if (!input) {
            return fail("Cannot open plan file: " + args.input);
        }

        json plan;
        input >> plan;
        if (!plan.value("ok", false) || !plan.contains("actions") ||
            !plan["actions"].is_array()) {
            return fail("Invalid plan document");
        }

        json* selected = nullptr;
        for (json& action : plan["actions"]) {
            if (action.value("issueId", std::string{}) == args.issue_id) {
                selected = &action;
                break;
            }
        }
        if (selected == nullptr) {
            return fail("Issue ID was not found in the plan");
        }

        const std::string code =
            selected->value("code", std::string("UNKNOWN"));
        const eda_fixer::PolicyDecision policy =
            eda_fixer::classify_issue(code);

        if (policy.level != eda_fixer::RiskLevel::Confirm) {
            return fail("Issue does not require interactive approval");
        }
        if (!eda_fixer::action_is_allowed(policy, args.action)) {
            return fail("Requested action is not allowed by policy");
        }
        if (!eda_fixer::is_executable_action(args.action)) {
            return fail("Requested action has no executable implementation");
        }
        if (args.action == "connect_pin" && args.target_net.empty()) {
            return fail("connect_pin requires --target-net");
        }
        if (args.action != "connect_pin" &&
            !args.target_net.empty()) {
            return fail("--target-net is only valid for connect_pin");
        }
        if (args.action == "set_property") {
            if (args.property != "Value" || args.value.empty()) {
                return fail(
                    "set_property currently requires --property Value "
                    "and a non-empty --value");
            }
        } else if (!args.property.empty() || !args.value.empty()) {
            return fail("--property and --value require set_property");
        }
        if (selected->value("status", std::string{}) !=
            "awaiting_approval") {
            return fail("Issue is not awaiting approval");
        }
        if (selected->value("fingerprint", std::string{}).empty()) {
            return fail("Plan issue has no stable fingerprint");
        }

        (*selected)["selectedAction"] = args.action;
        if (args.action == "connect_pin") {
            (*selected)["targetNet"] = args.target_net;
            if (plan.contains("netImpacts") &&
                plan["netImpacts"].is_object() &&
                plan["netImpacts"].contains(args.target_net)) {
                (*selected)["impact"] =
                    plan["netImpacts"][args.target_net];
            }
        } else if (args.action == "set_property") {
            (*selected)["property"] = args.property;
            (*selected)["propertyValue"] = args.value;
        }
        (*selected)["status"] = "approved";
        (*selected)["approval"] = {
            {"approved", true},
            {"approvalId", approval_id()},
            {"action", args.action},
            {"targetNet", args.target_net},
            {"impact",
             selected->value("impact", json::object())},
            {"property", args.property},
            {"propertyValue", args.value},
            {"selectionSource", args.selection_source},
            {"note", args.note},
            {"issueFingerprint",
             selected->value("fingerprint", std::string{})},
            {"planHash", eda_fixer::canonical_plan_hash(plan)},
            {"snapshotHash",
             eda_fixer::snapshot_manifest_hash(args.snapshot_root)},
            {"approvedAtUnix",
             std::chrono::duration_cast<std::chrono::seconds>(
                 std::chrono::system_clock::now().time_since_epoch())
                 .count()},
            {"expiresAtUnix",
             std::chrono::duration_cast<std::chrono::seconds>(
                 std::chrono::system_clock::now().time_since_epoch())
                     .count() +
                 86400},
        };

        std::ofstream output(args.output, std::ios::binary);
        if (!output) {
            return fail("Cannot write approved plan: " + args.output);
        }
        output << plan.dump(2) << '\n';
        output.close();

        std::cout << json({
                         {"ok", true},
                         {"issueId", args.issue_id},
                         {"action", args.action},
                         {"output", args.output},
                         {"approval", (*selected)["approval"]},
                     }).dump(2)
                  << '\n';
        return 0;
    } catch (const std::exception& error) {
        return fail(std::string("Approval failed: ") + error.what());
    }
}
