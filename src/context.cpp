#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <chrono>
#include <iostream>
#include <limits>
#include <filesystem>
#include <string>
#include <thread>
#include <vector>

#include "eda_api.hpp"
#include "eda_cli.hpp"
#include "json.hpp"

namespace {

using json = nlohmann::json;

struct Arguments {
    std::string cli = eda_fixer::default_eda_cli();
    std::string project;
    std::string schematic;
    std::string page;
    bool drc = false;
    bool new_session = false;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  context --project PATH [--schematic NAME] [--page NAME] \\\n"
        << "          [--cli PATH] [--drc] [--new-session]\n";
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

std::string normalize_project_path(std::string value) {
    value.erase(
        value.begin(),
        std::find_if(
            value.begin(), value.end(),
            [](unsigned char ch) { return !std::isspace(ch); }));
    value.erase(
        std::find_if(
            value.rbegin(), value.rend(),
            [](unsigned char ch) { return !std::isspace(ch); }).base(),
        value.end());
    if (value.size() >= 2 &&
        ((value.front() == '"' && value.back() == '"') ||
         (value.front() == '\'' && value.back() == '\''))) {
        value = value.substr(1, value.size() - 2);
    }
    std::replace(value.begin(), value.end(), '\\', '/');
    if (value.size() >= 3 &&
        std::isalpha(static_cast<unsigned char>(value[0])) &&
        value[1] == ':' && value[2] == '/') {
        const char drive = static_cast<char>(
            std::tolower(static_cast<unsigned char>(value[0])));
        value = "/mnt/" + std::string(1, drive) + value.substr(2);
    }
    while (value.size() > 1 && value.back() == '/') {
        value.pop_back();
    }
    return value;
}


std::string resolve_open_project_path(
    const std::string& value
) {
    const std::string normalized = normalize_project_path(value);
    std::error_code error;
    if (std::filesystem::is_directory(normalized, error) && !error) {
        std::vector<std::string> projects;
        for (const auto& entry :
             std::filesystem::directory_iterator(normalized, error)) {
            if (error) {
                break;
            }
            if (entry.is_regular_file(error) && !error &&
                entry.path().extension() == ".eprj3") {
                projects.push_back(entry.path().string());
            }
        }
        if (projects.size() == 1) {
            return projects.front();
        }
    }
    return normalized;
}

std::string lowercase_ascii(std::string value) {
    std::transform(
        value.begin(), value.end(), value.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
    return value;
}


std::string project_match_key(std::string value) {
    const auto bar = value.find('|');
    if (bar != std::string::npos) {
        value = value.substr(0, bar);
    }
    value = lowercase_ascii(value);
    const std::string prefix = "proprj";
    const std::string copy_token =
        "\xE5\xB7\xA5\xE4\xBD\x9C\xE5\x89\xAF\xE6\x9C\xAC";
    auto erase_all = [](std::string& target, const std::string& token) {
        if (token.empty()) return;
        std::size_t position = 0;
        while ((position = target.find(token, position)) !=
               std::string::npos) {
            target.erase(position, token.size());
        }
    };
    erase_all(value, prefix);
    erase_all(value, copy_token);
    std::string result;
    for (unsigned char ch : value) {
        if (ch >= 128 ||
            std::isalnum(ch) ||
            ch == '.' || ch == '_' || ch == '-') {
            if (ch == '.' || ch == '_' || ch == '-') {
                continue;
            }
            result.push_back(static_cast<char>(ch));
        }
    }
    return result;
}

std::string project_stem(const std::string& path) {
    const auto slash = path.find_last_of('/');
    const std::string name =
        slash == std::string::npos ? path : path.substr(slash + 1);
    const auto dot = name.find_last_of('.');
    return dot == std::string::npos ? name : name.substr(0, dot);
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

    for (int i = 1; i < argc; ++i) {
        const std::string option = argv[i];
        if (option == "--help") {
            usage();
            return 0;
        }
        if (option == "--drc") {
            args.drc = true;
            continue;
        }
        if (option == "--new-session") {
            args.new_session = true;
            continue;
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
    std::vector<json> alive_sessions;
    std::string session_id;
    const char* forced_session =
        std::getenv("EDA_FIXER_SESSION_ID");
    const bool session_pinned =
        forced_session != nullptr && *forced_session != '\0';
    if (session_pinned) {
        session_id = forced_session;
    }
    const std::string requested_project =
        normalize_project_path(args.project);
    const std::string open_project =
        resolve_open_project_path(args.project);
    const std::string requested_stem =
        lowercase_ascii(project_stem(requested_project));
    const std::string requested_key =
        project_match_key(requested_stem);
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
            alive_sessions.push_back(session);
            const std::string session_path =
                normalize_project_path(
                    string_field(session, "path"));
            const std::string session_title =
                lowercase_ascii(string_field(session, "title"));
            const bool path_matches =
                !session_path.empty() &&
                (session_path == requested_project ||
                 session_path == open_project);
            const std::string session_title_key =
                project_match_key(string_field(session, "title"));
            const bool title_matches =
                (!requested_stem.empty() &&
                 !session_title.empty() &&
                 session_title.find(requested_stem) !=
                     std::string::npos) ||
                (!requested_key.empty() &&
                 session_title_key == requested_key);
            if (!path_matches && !title_matches) {
                continue;
            }
            if (std::find(session_candidates.begin(),
                          session_candidates.end(), candidate) ==
                session_candidates.end()) {
                session_candidates.push_back(candidate);
            }
        }
    }

    if (args.new_session) {
        alive_sessions.clear();
        session_candidates.clear();
        session_id.clear();
    }

    if (!session_id.empty()) {
        // Callers that own a temporary session (for example mutation tests)
        // pin context to that exact session instead of guessing by path,
        // title, or project file size.
        session_candidates.clear();
    }

    eda_fixer::CliResponse info;
    const std::string query_code =
        "const list = await eda.dmt_Schematic.getAllSchematicsInfo(); "
        "return list;";

    auto wait_for_schematics = [&](const std::string& candidate) {
        eda_fixer::EdaCli probe(args.cli, candidate);
        for (int attempt = 0; attempt < 30; ++attempt) {
            auto response = probe.invoke(query_code);
            if (response.ok && response.body.contains("value") &&
                response.body["value"].is_array() &&
                !response.body["value"].empty()) {
                info = response;
                session_id = candidate;
                return true;
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(500));
        }
        return false;
    };

    for (const std::string& candidate : session_candidates) {
        if (wait_for_schematics(candidate)) {
            break;
        }
    }

    if (session_id.empty()) {
        std::error_code size_error;
        const auto requested_size =
            std::filesystem::file_size(open_project, size_error);
        if (!size_error && requested_size > 0) {
            std::string best_candidate;
            std::uintmax_t best_delta =
                std::numeric_limits<std::uintmax_t>::max();
            const std::string size_probe_code =
                "const list = await eda.dmt_Schematic.getAllSchematicsInfo(); "
                "let projectFileSize = null; "
                "try { "
                "  const file = await eda.sys_FileManager.getProjectFile("
                "    '__eda_fixer_probe', '', 'epro2'); "
                "  if (file && typeof file.size === 'number') "
                "projectFileSize = file.size; "
                "} catch (error) {} "
                "return { "
                "  schematics: Array.isArray(list) ? list : [], "
                "  projectFileSize "
                "};";
            for (const json& session : alive_sessions) {
                const std::string candidate =
                    string_field(session, "sessionId");
                if (candidate.empty()) {
                    continue;
                }
                eda_fixer::EdaCli probe(args.cli, candidate);
                auto response = probe.invoke(size_probe_code);
                if (!response.ok || !response.body.contains("value") ||
                    !response.body["value"].is_object()) {
                    continue;
                }
                const json& value = response.body["value"];
                if (!value.contains("schematics") ||
                    !value["schematics"].is_array() ||
                    value["schematics"].empty() ||
                    !value.contains("projectFileSize") ||
                    !value["projectFileSize"].is_number()) {
                    continue;
                }
                const auto exported_size = static_cast<std::uintmax_t>(
                    value["projectFileSize"].get<double>());
                if (exported_size == 0) {
                    continue;
                }
                const std::uintmax_t delta =
                    exported_size > requested_size
                        ? exported_size - requested_size
                        : requested_size - exported_size;
                if (delta < best_delta) {
                    best_delta = delta;
                    best_candidate = candidate;
                }
            }
            const std::uintmax_t tolerance =
                std::max<std::uintmax_t>(65536, requested_size / 10);
            if (!best_candidate.empty() && best_delta <= tolerance) {
                session_candidates.push_back(best_candidate);
                wait_for_schematics(best_candidate);
            }
        }
    }

    if (session_id.empty() && !session_candidates.empty()) {
        std::cerr << "Matching EDA window exists but context is not ready\n";
        for (const json& session : alive_sessions) {
            std::cerr << "session="
                      << string_field(session, "sessionId")
                      << " origin="
                      << string_field(session, "origin")
                      << " path="
                      << string_field(session, "path")
                      << " title="
                      << string_field(session, "title") << '\n';
        }
        return fail("Failed to query schematic context");
    }

    if (session_id.empty()) {
        const auto opened =
            cli.execute({"open", "--path",
                         eda_fixer::to_windows_path(open_project)});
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
    const int context_attempts = session_pinned ? 120 : 20;
    for (int attempt = 0; attempt < context_attempts; ++attempt) {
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

    json result = {
        {"ok", true},
        {"sessionId", session_id},
        {"projectPath", args.project},
        {"projectId", project_id},
        {"schematicName",
         string_field(*selected_schematic, "name")},
        {"pageName", string_field(*selected_page, "name")},
        {"pageUuid", string_field(*selected_page, "uuid")},
        {"available", choices},
    };

    if (args.drc) {
        const std::string page_uuid =
            string_field(*selected_page, "uuid");
        if (page_uuid.empty()) {
            return fail("Selected schematic page has no UUID");
        }
        const std::string code =
            "const pageUuid = " + json(page_uuid).dump() + "; " +
            "const tabId = await "
            "eda.dmt_EditorControl.openDocument(pageUuid); " +
            "const ready = tabId ? await "
            "eda.dmt_EditorControl.waitForDocumentReady(tabId) : false; " +
            "if (!ready) return { stage: 'document-not-ready', tabId }; " +
            "const consistent = await "
            "eda.sch_Document.waitForAllDocsConsistent({" +
            "timeoutMs:60000}); " +
            "const afterDrc = await "
            "eda.sch_Drc.check(true, false, true); " +
            "return { stage: '', tabId, consistent, afterDrc };";
        eda_fixer::EdaCli session_cli(args.cli, session_id);
        const auto drc_response = session_cli.invoke(code);
        if (!drc_response.ok ||
            !drc_response.body.contains("value") ||
            !drc_response.body["value"].is_object()) {
            if (!drc_response.body.is_null()) {
                std::cerr << drc_response.body.dump(2) << '\n';
            } else {
                std::cerr << drc_response.error << '\n'
                          << drc_response.raw << '\n';
            }
            return fail("Failed to run reopened-project DRC");
        }
        const json& drc_value = drc_response.body["value"];
        if (drc_value.value("stage", std::string{}).size() != 0) {
            std::cerr << drc_value.dump(2) << '\n';
            return fail("Reopened project document is not ready");
        }
        if (!drc_value.contains("afterDrc") ||
            !drc_value["afterDrc"].is_array()) {
            std::cerr << drc_value.dump(2) << '\n';
            return fail("Reopened-project DRC returned no results");
        }
        result["drcReady"] = true;
        result["drcConsistent"] =
            drc_value.value("consistent", json(nullptr));
        result["drc"] = drc_value["afterDrc"];
    }

    std::cout << result.dump(2) << '\n';
    return 0;
}
