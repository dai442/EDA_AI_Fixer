#include <cstdlib>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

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

        std::size_t index = 0;
        for (const json& issue : detection["issues"]) {
            ++index;
            const std::string code =
                issue.value("code", std::string("UNKNOWN"));
            const eda_fixer::PolicyDecision policy =
                eda_fixer::classify_issue(code);

            json action = {
                {"issueId", "issue-" + std::to_string(index)},
                {"code", code},
                {"rule", issue.value("rule", std::string{})},
                {"fingerprint",
                 issue.value("fingerprint", std::string{})},
                {"severity", issue.value("severity", std::string("warning"))},
                {"message", issue.value("message", std::string{})},
                {"designator",
                 issue.value("designator", std::string{})},
                {"primitiveIds",
                 issue.value("primitiveIds", json::array())},
                {"riskLevel", eda_fixer::risk_level_name(policy.level)},
                {"status", plan_status(policy.level)},
                {"requiresHumanApproval",
                 policy.requires_human_approval},
                {"autoRepairable", policy.auto_repairable},
                {"allowedActions", policy.allowed_actions},
                {"selectedAction", nullptr},
                {"reason", policy.reason},
            };

            switch (policy.level) {
                case eda_fixer::RiskLevel::Auto:
                    ++auto_count;
                    if (!policy.allowed_actions.empty()) {
                        action["selectedAction"] =
                            policy.allowed_actions.front();
                    }
                    break;
                case eda_fixer::RiskLevel::Confirm:
                    ++approval_count;
                    break;
                case eda_fixer::RiskLevel::Suggest:
                    ++suggestion_count;
                    break;
                case eda_fixer::RiskLevel::Refuse:
                    ++blocked_count;
                    break;
            }

            actions.push_back(std::move(action));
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
                     }).dump(2)
                  << '\n';
        return 0;
    } catch (const std::exception& error) {
        return fail(std::string("Planning failed: ") + error.what());
    }
}
