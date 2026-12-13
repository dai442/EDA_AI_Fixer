#include <algorithm>
#include <cstdlib>
#include <chrono>
#include <iostream>
#include <string>
#include <thread>
#include <vector>

#include "eda_api.hpp"
#include "json.hpp"

namespace {

using json = nlohmann::json;

struct Arguments {
    std::string cli =
        "/mnt/d/Users/23012/AppData/Local/Programs/lceda-pro/lceda-pro.exe";
    std::string project;
    std::string schematic;
    std::string page;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  context --project PATH [--schematic NAME] [--page NAME] \\\n"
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

int fail(const std::string& message) {
    std::cerr << message << '\n';
    return 1;
}

std::string string_field(const json& object, const char* key,
                         const std::string& fallback = {}) {
    if (object.is_object() && object.contains(key) &&
        object[key].is_string()) {
        return object[key].get<std::string>();
    }
    return fallback;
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
        } else if (option == "--project") {
            parsed = read_argument(argc, argv, i, args.project);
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

    if (args.project.empty()) {
        usage();
        return 2;
    }

    eda_fixer::EdaCli cli(args.cli, "");
    std::vector<std::string> session_candidates;
    const auto sessions = cli.execute({"session", "list"});
    if (sessions.ok && sessions.body.contains("value") &&
        sessions.body["value"].is_array()) {
        for (const json& session : sessions.body["value"]) {
            if (string_field(session, "status") != "alive") {
                continue;
            }
            const std::string candidate =
                string_field(session, "sessionId");
            if (candidate.empty()) {
                continue;
            }
            if (string_field(session, "origin") == "user") {
                session_candidates.push_back(candidate);
            }
        }
        for (const json& session : sessions.body["value"]) {
            if (string_field(session, "status") != "alive") {
                continue;
            }
            if (string_field(session, "path") != args.project) {
                continue;
            }
            const std::string candidate =
                string_field(session, "sessionId");
            if (!candidate.empty() &&
                std::find(session_candidates.begin(),
                          session_candidates.end(), candidate) ==
                    session_candidates.end()) {
                session_candidates.push_back(candidate);
            }
        }
    }

    std::string session_id;
    eda_fixer::CliResponse probe_info;
    const std::string query_code =
        "const list = await eda.dmt_Schematic.getAllSchematicsInfo(); "
        "return list;";

    for (const std::string& candidate : session_candidates) {
        eda_fixer::EdaCli probe(args.cli, candidate);
        probe_info = probe.invoke(query_code);
        if (probe_info.ok && probe_info.body.contains("value") &&
            probe_info.body["value"].is_array() &&
            !probe_info.body["value"].empty()) {
            session_id = candidate;
            break;
        }
    }

    if (session_id.empty()) {
        const auto opened =
            cli.execute({"open", "--path", args.project});
        if (!opened.ok || !opened.body.contains("value") ||
            !opened.body["value"].is_object()) {
            std::cerr << opened.raw << '\n';
            return fail("Failed to open project");
        }
        session_id =
            string_field(opened.body["value"], "sessionId");
    }
    if (session_id.empty()) {
        return fail("EDA did not return a session ID");
    }

    eda_fixer::EdaCli session(args.cli, session_id);
    eda_fixer::CliResponse info;
    for (int attempt = 0; attempt < 20; ++attempt) {
        info = session.invoke(
            "const list = await eda.dmt_Schematic.getAllSchematicsInfo(); "
            "return list;");
        if (info.ok && info.body.contains("value") &&
            info.body["value"].is_array() &&
            !info.body["value"].empty()) {
            break;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(500));
    }
    if (!info.ok || !info.body.contains("value") ||
        !info.body["value"].is_array() ||
        info.body["value"].empty()) {
        std::cerr << info.raw << '\n';
        return fail("Failed to query schematic context");
    }

    const json& schematics = info.body["value"];
    const json* selected_schematic = nullptr;
    for (const json& schematic : schematics) {
        if (args.schematic.empty() ||
            string_field(schematic, "name") == args.schematic) {
            selected_schematic = &schematic;
            break;
        }
    }
    if (selected_schematic == nullptr) {
        return fail("Requested schematic was not found");
    }

    if (!selected_schematic->contains("page") ||
        !(*selected_schematic)["page"].is_array() ||
        (*selected_schematic)["page"].empty()) {
        return fail("Selected schematic has no pages");
    }

    const json* selected_page = nullptr;
    for (const json& page : (*selected_schematic)["page"]) {
        if (args.page.empty() ||
            string_field(page, "name") == args.page) {
            selected_page = &page;
            break;
        }
    }
    if (selected_page == nullptr) {
        return fail("Requested schematic page was not found");
    }

    const std::string project_id =
        string_field(*selected_schematic, "parentProjectUuid");
    if (project_id.empty()) {
        return fail("Selected schematic has no project UUID");
    }

    json choices = json::array();
    for (const json& schematic : schematics) {
        json pages = json::array();
        if (schematic.contains("page") && schematic["page"].is_array()) {
            for (const json& page : schematic["page"]) {
                pages.push_back({
                    {"name", string_field(page, "name")},
                    {"uuid", string_field(page, "uuid")},
                });
            }
        }
        choices.push_back({
            {"name", string_field(schematic, "name")},
            {"uuid", string_field(schematic, "uuid")},
            {"pages", pages},
        });
    }

    std::cout << json({
                     {"ok", true},
                     {"sessionId", session_id},
                     {"projectPath", args.project},
                     {"projectId", project_id},
                     {"schematicName",
                      string_field(*selected_schematic, "name")},
                     {"pageName",
                      string_field(*selected_page, "name")},
                     {"pageUuid",
                      string_field(*selected_page, "uuid")},
                     {"available", choices},
                 }).dump(2)
              << '\n';
    return 0;
}
