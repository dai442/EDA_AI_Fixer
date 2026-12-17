#include <openssl/evp.h>
#include <optional>
#include "project_lock.hpp"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "json.hpp"

namespace {

namespace fs = std::filesystem;
using json = nlohmann::json;

constexpr const char* kManifestName = ".eda_fixer_snapshot.json";

struct Arguments {
    std::string command;
    std::string project;
    std::string target;
    std::string root;
    std::string rescue;
    std::string expect_fingerprint;
    bool apply = false;
    bool in_place = false;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  snapshot create --project DIR --target DIR\n"
        << "  snapshot verify --root DIR\n"
        << "  snapshot compare --project DIR --root DIR\n"
        << "  snapshot restore --project DIR --root DIR \\\n"
        << "                   --rescue DIR [--expect-fingerprint SHA256] [--apply] [--in-place]\n";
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

std::string sha256_file(const fs::path& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open " + path.string());
    }

    EVP_MD_CTX* context = EVP_MD_CTX_new();
    if (context == nullptr) {
        throw std::runtime_error("EVP_MD_CTX_new failed");
    }

    if (EVP_DigestInit_ex(context, EVP_sha256(), nullptr) != 1) {
        EVP_MD_CTX_free(context);
        throw std::runtime_error("EVP_DigestInit_ex failed");
    }

    std::array<char, 64 * 1024> buffer{};
    while (input) {
        input.read(buffer.data(), static_cast<std::streamsize>(buffer.size()));
        const std::streamsize count = input.gcount();
        if (count > 0 &&
            EVP_DigestUpdate(context, buffer.data(),
                             static_cast<std::size_t>(count)) != 1) {
            EVP_MD_CTX_free(context);
            throw std::runtime_error("EVP_DigestUpdate failed");
        }
    }

    unsigned char digest[EVP_MAX_MD_SIZE]{};
    unsigned int digest_size = 0;
    if (EVP_DigestFinal_ex(context, digest, &digest_size) != 1) {
        EVP_MD_CTX_free(context);
        throw std::runtime_error("EVP_DigestFinal_ex failed");
    }
    EVP_MD_CTX_free(context);

    std::ostringstream output;
    output << std::hex << std::setfill('0');
    for (unsigned int i = 0; i < digest_size; ++i) {
        output << std::setw(2) << static_cast<unsigned int>(digest[i]);
    }
    return output.str();
}

std::string sha256_text(const std::string& text) {
    EVP_MD_CTX* context = EVP_MD_CTX_new();
    if (context == nullptr) {
        throw std::runtime_error("EVP_MD_CTX_new failed");
    }
    if (EVP_DigestInit_ex(context, EVP_sha256(), nullptr) != 1) {
        EVP_MD_CTX_free(context);
        throw std::runtime_error("EVP_DigestInit_ex failed");
    }
    if (EVP_DigestUpdate(context, text.data(), text.size()) != 1) {
        EVP_MD_CTX_free(context);
        throw std::runtime_error("EVP_DigestUpdate failed");
    }

    unsigned char digest[EVP_MAX_MD_SIZE]{};
    unsigned int digest_size = 0;
    if (EVP_DigestFinal_ex(context, digest, &digest_size) != 1) {
        EVP_MD_CTX_free(context);
        throw std::runtime_error("EVP_DigestFinal_ex failed");
    }
    EVP_MD_CTX_free(context);

    std::ostringstream output;
    output << std::hex << std::setfill('0');
    for (unsigned int i = 0; i < digest_size; ++i) {
        output << std::setw(2) << static_cast<unsigned int>(digest[i]);
    }
    return output.str();
}

std::vector<fs::path> collect_files(const fs::path& root) {
    std::vector<fs::path> files;
    for (const auto& entry : fs::recursive_directory_iterator(root)) {
        if (!entry.is_regular_file()) {
            continue;
        }
        if (entry.path().filename() == kManifestName) {
            continue;
        }
        files.push_back(fs::relative(entry.path(), root));
    }
    std::sort(files.begin(), files.end());
    return files;
}

json build_manifest(const fs::path& root) {
    json files = json::array();
    for (const fs::path& relative : collect_files(root)) {
        const fs::path absolute = root / relative;
        files.push_back({
            {"path", relative.generic_string()},
            {"size", fs::file_size(absolute)},
            {"sha256", sha256_file(absolute)},
        });
    }
    return {
        {"format", "EDA_AI_Fixer snapshot v1"},
        {"fileCount", files.size()},
        {"files", files},
    };
}

std::string fingerprint_files(const json& files) {
    return sha256_text(files.dump());
}

std::string snapshot_fingerprint(const json& manifest) {
    return fingerprint_files(manifest["files"]);
}

std::string project_fingerprint(
    const fs::path& project,
    const std::string& project_kind,
    const std::string& archive_name = std::string{}
) {
    if (project_kind == "archive-file") {
        if (!fs::is_regular_file(project)) {
            return std::string{};
        }
        json archive_files = json::array();
        archive_files.push_back({
            {"path", archive_name.empty()
                         ? project.filename().string()
                         : archive_name},
            {"size", fs::file_size(project)},
            {"sha256", sha256_file(project)},
        });
        return fingerprint_files(archive_files);
    }
    if (!fs::is_directory(project)) {
        return std::string{};
    }
    return fingerprint_files(build_manifest(project)["files"]);
}

bool is_archive_project(const fs::path& path) {
    std::error_code error;
    return fs::is_regular_file(path, error) &&
           path.extension() == ".epro2";
}

fs::path resolve_project_path(const std::string& value) {
    fs::path path = fs::absolute(value);
    std::error_code error;
    if (fs::is_regular_file(path, error) &&
        path.extension() != ".epro2") {
        path = path.parent_path();
    }
    return path;
}

bool is_within(const fs::path& child, const fs::path& parent) {
    const fs::path normalized_child = fs::weakly_canonical(child);
    const fs::path normalized_parent = fs::weakly_canonical(parent);
    auto child_it = normalized_child.begin();
    auto parent_it = normalized_parent.begin();
    for (; parent_it != normalized_parent.end(); ++parent_it, ++child_it) {
        if (child_it == normalized_child.end() || *child_it != *parent_it) {
            return false;
        }
    }
    return true;
}

void copy_tree_contents(
    const fs::path& source,
    const fs::path& target,
    bool overwrite) {
    fs::create_directories(target);
    std::vector<fs::path> relative_paths;
    for (const auto& entry :
         fs::recursive_directory_iterator(source)) {
        relative_paths.push_back(
            fs::relative(entry.path(), source));
    }
    for (const fs::path& relative : relative_paths) {
        const fs::path source_path = source / relative;
        const fs::path target_path = target / relative;
        if (fs::is_directory(source_path)) {
            fs::create_directories(target_path);
        } else if (fs::is_regular_file(source_path)) {
            fs::create_directories(target_path.parent_path());
            fs::copy_file(
                source_path,
                target_path,
                overwrite
                    ? fs::copy_options::overwrite_existing
                    : fs::copy_options::none);
        }
    }
}

std::set<std::string> relative_files(const fs::path& root) {
    std::set<std::string> result;
    for (const auto& entry :
         fs::recursive_directory_iterator(root)) {
        if (entry.is_regular_file()) {
            result.insert(
                fs::relative(entry.path(), root).generic_string());
        }
    }
    return result;
}

void remove_unexpected_files(
    const fs::path& root,
    const std::set<std::string>& expected) {
    std::vector<fs::path> removals;
    for (const auto& entry :
         fs::recursive_directory_iterator(root)) {
        if (!entry.is_regular_file()) {
            continue;
        }
        const std::string relative =
            fs::relative(entry.path(), root).generic_string();
        if (expected.find(relative) == expected.end()) {
            removals.push_back(entry.path());
        }
    }
    for (const fs::path& path : removals) {
        fs::remove(path);
    }
}

std::set<std::string> manifest_paths(const json& manifest) {
    std::set<std::string> result;
    for (const json& item : manifest["files"]) {
        const std::string relative =
            item.value("path", std::string{});
        if (!relative.empty()) {
            result.insert(relative);
        }
    }
    return result;
}

int create_snapshot(const Arguments& args) {
    const fs::path project = resolve_project_path(args.project);
    const fs::path target = args.target;
    const bool archive = is_archive_project(project);

    if (!archive && !fs::is_directory(project)) {
        return fail("Project path is not a supported directory or .epro2 file");
    }
    if (fs::exists(target)) {
        return fail("Snapshot target already exists");
    }
    if (!archive && is_within(target, project)) {
        return fail("Snapshot target cannot be inside the project");
    }

    if (!archive) {
        std::size_t eprj3_count = 0;
        for (const auto& entry : fs::directory_iterator(project)) {
            if (entry.is_regular_file() &&
                entry.path().extension() == ".eprj3") {
                ++eprj3_count;
            }
        }
        if (eprj3_count != 1) {
            return fail(
                "Project directory must contain exactly one .eprj3 file");
        }
    }

    try {
        fs::create_directories(target);
        json manifest;
        if (archive) {
            fs::copy_file(
                project, target / project.filename(),
                fs::copy_options::overwrite_existing);
            manifest = build_manifest(target);
            manifest["projectKind"] = "archive-file";
            manifest["archiveName"] = project.filename().string();
        } else {
            for (const auto& entry : fs::directory_iterator(project)) {
                fs::copy(entry.path(), target / entry.path().filename(),
                         fs::copy_options::recursive |
                             fs::copy_options::copy_symlinks);
            }
            manifest = build_manifest(target);
            manifest["projectKind"] = "directory";
        }

        std::ofstream output(target / kManifestName, std::ios::binary);
        if (!output) {
            return fail("Cannot write snapshot manifest");
        }
        output << manifest.dump(2) << '\n';

        std::cout << json({
                         {"ok", true},
                         {"command", "create"},
                         {"project", fs::absolute(project).string()},
                         {"projectKind", manifest["projectKind"]},
                         {"snapshot", fs::absolute(target).string()},
                         {"fileCount", manifest["fileCount"]},
                     }).dump(2)
                  << '\n';
        return 0;
    } catch (const std::exception& error) {
        return fail(std::string("Snapshot creation failed: ") +
                    error.what());
    }
}

int verify_snapshot(const Arguments& args) {
    const fs::path root = args.root;
    const fs::path manifest_path = root / kManifestName;

    if (!fs::is_directory(root) || !fs::is_regular_file(manifest_path)) {
        return fail("Snapshot root or manifest is missing");
    }

    try {
        std::ifstream input(manifest_path, std::ios::binary);
        json manifest;
        input >> manifest;

        json problems = json::array();
        std::size_t verified = 0;

        if (!manifest.contains("files") || !manifest["files"].is_array()) {
            return fail("Snapshot manifest has no files list");
        }

        for (const json& item : manifest["files"]) {
            const std::string relative =
                item.value("path", std::string{});
            if (relative.empty()) {
                problems.push_back({
                    {"path", relative},
                    {"error", "missing path in manifest"},
                });
                continue;
            }

            const fs::path file = root / fs::path(relative);
            if (!fs::is_regular_file(file)) {
                problems.push_back({
                    {"path", relative},
                    {"error", "file is missing"},
                });
                continue;
            }

            const std::string hash = sha256_file(file);
            if (hash != item.value("sha256", std::string{})) {
                problems.push_back({
                    {"path", relative},
                    {"error", "sha256 mismatch"},
                    {"expected", item.value("sha256", std::string{})},
                    {"actual", hash},
                });
                continue;
            }
            ++verified;
        }

        std::cout << json({
                         {"ok", problems.empty()},
                         {"command", "verify"},
                         {"snapshot", fs::absolute(root).string()},
                         {"verifiedFiles", verified},
                         {"problems", problems},
                     }).dump(2)
                  << '\n';
        return problems.empty() ? 0 : 1;
    } catch (const std::exception& error) {
        return fail(std::string("Snapshot verification failed: ") +
                    error.what());
    }
}

int compare_project(const Arguments& args) {
    const fs::path project = resolve_project_path(args.project);
    const fs::path root = args.root;
    const fs::path manifest_path = root / kManifestName;

    if (!fs::is_directory(root) ||
        !fs::is_regular_file(manifest_path)) {
        return fail("Snapshot root or manifest is missing");
    }

    try {
        std::ifstream input(manifest_path, std::ios::binary);
        json manifest;
        input >> manifest;
        if (!manifest.contains("files") || !manifest["files"].is_array()) {
            return fail("Snapshot manifest has no files list");
        }
        const std::string project_kind =
            manifest.value("projectKind", std::string("directory"));

        if (project_kind == "archive-file") {
            if (!fs::is_regular_file(project)) {
                return fail("Project archive file is missing");
            }
            const std::string archive_name = manifest.value(
                "archiveName", project.filename().string());
            const fs::path snapshot_file = root / archive_name;
            std::string expected_hash;
            for (const json& item : manifest["files"]) {
                if (item.value("path", std::string{}) == archive_name) {
                    expected_hash =
                        item.value("sha256", std::string{});
                    break;
                }
            }
            if (expected_hash.empty() ||
                !fs::is_regular_file(snapshot_file)) {
                return fail("Snapshot archive entry is missing");
            }
            const std::string actual_hash = sha256_file(project);
            const bool identical = actual_hash == expected_hash;
            const std::string current_fingerprint =
                project_fingerprint(project, project_kind, archive_name);
            const std::string expected_fingerprint =
                snapshot_fingerprint(manifest);
            json modified = json::array();
            if (!identical) {
                modified.push_back({
                    {"path", archive_name},
                    {"expected", expected_hash},
                    {"actual", actual_hash},
                });
            }
            std::cout << json({
                             {"ok", true},
                             {"command", "compare"},
                             {"projectKind", project_kind},
                             {"identical", identical},
                             {"project", fs::absolute(project).string()},
                             {"snapshot", fs::absolute(root).string()},
                             {"projectFingerprint", current_fingerprint},
                               {"snapshotFingerprint", expected_fingerprint},
                               {"unchangedFiles", identical ? 1 : 0},
                             {"added", json::array()},
                             {"removed", json::array()},
                             {"modified", modified},
                         }).dump(2)
                      << '\n';
            return 0;
        }

        if (!fs::is_directory(project)) {
            return fail("Project directory, snapshot root or manifest is missing");
        }

        std::map<std::string, std::string> expected;
        for (const json& item : manifest["files"]) {
            const std::string relative =
                item.value("path", std::string{});
            if (!relative.empty()) {
                expected[relative] =
                    item.value("sha256", std::string{});
            }
        }

        std::set<std::string> actual_paths;
        json added = json::array();
        json removed = json::array();
        json modified = json::array();
        std::size_t unchanged = 0;

        json current_files = json::array();
        for (const fs::path& relative : collect_files(project)) {
            const std::string path = relative.generic_string();
            actual_paths.insert(path);
            const std::string hash = sha256_file(project / relative);
            current_files.push_back({
                {"path", path},
                {"size", fs::file_size(project / relative)},
                {"sha256", hash},
            });

            const auto expected_it = expected.find(path);
            if (expected_it == expected.end()) {
                added.push_back(path);
                continue;
            }

            if (hash != expected_it->second) {
                modified.push_back({
                    {"path", path},
                    {"expected", expected_it->second},
                    {"actual", hash},
                });
            } else {
                ++unchanged;
            }
        }

        const std::string current_fingerprint =
            fingerprint_files(current_files);
        const std::string expected_fingerprint =
            snapshot_fingerprint(manifest);

        for (const auto& entry : expected) {
            if (actual_paths.find(entry.first) == actual_paths.end()) {
                removed.push_back(entry.first);
            }
        }

        const bool identical = added.empty() && removed.empty() &&
                               modified.empty();
        std::cout << json({
                         {"ok", true},
                         {"command", "compare"},
                         {"projectKind", project_kind},
                         {"identical", identical},
                         {"project", fs::absolute(project).string()},
                         {"snapshot", fs::absolute(root).string()},
                         {"projectFingerprint", current_fingerprint},
                               {"snapshotFingerprint", expected_fingerprint},
                               {"unchangedFiles", unchanged},
                         {"added", added},
                         {"removed", removed},
                         {"modified", modified},
                     }).dump(2)
                  << '\n';
        return 0;
    } catch (const std::exception& error) {
        return fail(std::string("Snapshot comparison failed: ") +
                    error.what());
    }
}

int restore_project(const Arguments& args) {
    const fs::path project = resolve_project_path(args.project);
    const fs::path root = args.root;
    const fs::path rescue = args.rescue;
    const fs::path manifest_path = root / kManifestName;

    if (!fs::is_directory(root) ||
        !fs::is_regular_file(manifest_path)) {
        return fail("Snapshot root or manifest is missing");
    }
    if (fs::exists(rescue)) {
        return fail("Rescue target already exists");
    }

    try {
        std::ifstream manifest_input(manifest_path, std::ios::binary);
        json manifest;
        manifest_input >> manifest;
        if (!manifest.contains("files") || !manifest["files"].is_array()) {
            return fail("Snapshot manifest has no files list");
        }
        const std::string project_kind =
            manifest.value("projectKind", std::string("directory"));

        if (fs::weakly_canonical(project.parent_path()) !=
            fs::weakly_canonical(rescue.parent_path())) {
            return fail("Rescue path must be a sibling of the project");
        }

        if (project_kind == "archive-file") {
            const std::string archive_name = manifest.value(
                "archiveName", project.filename().string());
            const fs::path snapshot_file = root / archive_name;
            std::string expected_hash;
            for (const json& item : manifest["files"]) {
                if (item.value("path", std::string{}) == archive_name) {
                    expected_hash =
                        item.value("sha256", std::string{});
                    break;
                }
            }
            if (expected_hash.empty() ||
                !fs::is_regular_file(snapshot_file) ||
                sha256_file(snapshot_file) != expected_hash) {
                return fail(
                    "Snapshot archive failed verification; restore refused");
            }
            if (fs::exists(project) && !fs::is_regular_file(project)) {
                return fail("Project archive path is not a regular file");
            }

            const std::string current_fingerprint =
                fs::is_regular_file(project)
                    ? project_fingerprint(
                          project, project_kind, archive_name)
                    : std::string{};
            if (!args.expect_fingerprint.empty() &&
                current_fingerprint != args.expect_fingerprint) {
                return fail(
                    "Project fingerprint does not match expected value; "
                    "restore refused");
            }

            if (!args.apply) {
                std::cout << json({
                                 {"ok", true},
                                 {"command", "restore"},
                                 {"dryRun", true},
                                 {"projectKind", project_kind},
                                 {"project", fs::absolute(project).string()},
                                 {"snapshot", fs::absolute(root).string()},
                                 {"rescue", fs::absolute(rescue).string()},
                                 {"message",
                                  "Close the EDA session, then rerun with --apply"},
                             }).dump(2)
                          << '\n';
                return 0;
            }

            if (args.in_place) {
                bool backed_up = false;
                try {
                    if (fs::exists(project)) {
                        fs::copy_file(project, rescue);
                        backed_up = true;
                    }
                    fs::copy_file(
                        snapshot_file,
                        project,
                        fs::copy_options::overwrite_existing);
                    if (sha256_file(project) != expected_hash) {
                        throw std::runtime_error(
                            "restored archive hash does not match snapshot");
                    }
                    std::cout << json({
                                     {"ok", true},
                                     {"command", "restore"},
                                     {"inPlace", true},
                                     {"projectKind", project_kind},
                                     {"project", fs::absolute(project).string()},
                                     {"snapshot", fs::absolute(root).string()},
                                     {"rescue", fs::absolute(rescue).string()},
                                     {"verifiedFiles", 1},
                                 }).dump(2)
                              << '\n';
                    return 0;
                } catch (...) {
                    if (backed_up) {
                        std::error_code restore_error;
                        fs::copy_file(
                            rescue, project,
                            fs::copy_options::overwrite_existing,
                            restore_error);
                    }
                    throw;
                }
            }

            bool moved = false;
            bool created = false;
            try {
                if (fs::exists(project)) {
                    fs::rename(project, rescue);
                    moved = true;
                }
                fs::copy_file(snapshot_file, project);
                created = true;
                if (sha256_file(project) != expected_hash) {
                    throw std::runtime_error(
                        "restored archive hash does not match snapshot");
                }
                std::cout << json({
                                 {"ok", true},
                                 {"command", "restore"},
                                 {"projectKind", project_kind},
                                 {"project", fs::absolute(project).string()},
                                 {"snapshot", fs::absolute(root).string()},
                                 {"rescue", fs::absolute(rescue).string()},
                                 {"verifiedFiles", 1},
                             }).dump(2)
                          << '\n';
                return 0;
            } catch (...) {
                std::error_code remove_error;
                if (created) {
                    fs::remove(project, remove_error);
                }
                if (moved) {
                    std::error_code rename_error;
                    fs::rename(rescue, project, rename_error);
                }
                throw;
            }
        }

        if (!fs::is_directory(project)) {
            return fail("Project directory, snapshot root or manifest is missing");
        }
        if (project.filename().empty()) {
            return fail("Refusing to restore an unsafe project path");
        }
        if (is_within(root, project)) {
            return fail("Snapshot root cannot be inside the project");
        }

        std::size_t eprj3_count = 0;
        for (const auto& entry : fs::directory_iterator(project)) {
            if (entry.is_regular_file() &&
                entry.path().extension() == ".eprj3") {
                ++eprj3_count;
            }
        }
        if (eprj3_count != 1) {
            return fail(
                "Project directory must contain exactly one .eprj3 file");
        }

        json snapshot_problems = json::array();
        for (const json& item : manifest["files"]) {
            const std::string relative =
                item.value("path", std::string{});
            const fs::path file = root / fs::path(relative);
            if (relative.empty() || !fs::is_regular_file(file) ||
                sha256_file(file) !=
                    item.value("sha256", std::string{})) {
                snapshot_problems.push_back(relative);
            }
        }
        if (!snapshot_problems.empty()) {
            std::cerr << snapshot_problems.dump(2) << '\n';
            return fail("Snapshot failed verification; restore refused");
        }

        const std::string current_fingerprint =
            project_fingerprint(project, project_kind);
        if (!args.expect_fingerprint.empty() &&
            current_fingerprint != args.expect_fingerprint) {
            return fail(
                "Project fingerprint does not match expected value; "
                "restore refused");
        }

        if (!args.apply) {
            std::cout << json({
                             {"ok", true},
                             {"command", "restore"},
                             {"dryRun", true},
                             {"projectKind", project_kind},
                             {"project", fs::absolute(project).string()},
                             {"snapshot", fs::absolute(root).string()},
                             {"rescue", fs::absolute(rescue).string()},
                             {"message",
                              "Close the EDA session, then rerun with --apply"},
                         }).dump(2)
                      << '\n';
            return 0;
        }

        if (args.in_place) {
            bool backed_up = false;
            try {
                copy_tree_contents(project, rescue, false);
                backed_up = true;
                const std::set<std::string> expected =
                    manifest_paths(manifest);
                for (const json& item : manifest["files"]) {
                    const std::string relative =
                        item.value("path", std::string{});
                    if (relative.empty()) {
                        continue;
                    }
                    const fs::path source_file =
                        root / fs::path(relative);
                    const fs::path target_file =
                        project / fs::path(relative);
                    fs::create_directories(
                        target_file.parent_path());
                    fs::copy_file(
                        source_file,
                        target_file,
                        fs::copy_options::overwrite_existing);
                }
                remove_unexpected_files(project, expected);
                const json restored = build_manifest(project);
                if (restored["files"] != manifest["files"]) {
                    throw std::runtime_error(
                        "restored project hashes do not match the snapshot");
                }
                std::cout << json({
                                 {"ok", true},
                                 {"command", "restore"},
                                 {"inPlace", true},
                                 {"projectKind", project_kind},
                                 {"project", fs::absolute(project).string()},
                                 {"snapshot", fs::absolute(root).string()},
                                 {"rescue", fs::absolute(rescue).string()},
                                 {"verifiedFiles", restored["fileCount"]},
                             }).dump(2)
                          << '\n';
                return 0;
            } catch (...) {
                if (backed_up) {
                    try {
                        copy_tree_contents(
                            rescue, project, true);
                        remove_unexpected_files(
                            project,
                            relative_files(rescue));
                    } catch (...) {
                    }
                }
                throw;
            }
        }

        bool moved = false;
        try {
            fs::rename(project, rescue);
            moved = true;
            fs::create_directories(project);

            for (const auto& entry : fs::directory_iterator(root)) {
                if (entry.path().filename() == kManifestName) {
                    continue;
                }
                fs::copy(entry.path(), project / entry.path().filename(),
                         fs::copy_options::recursive |
                             fs::copy_options::copy_symlinks);
            }

            const json restored = build_manifest(project);
            if (restored["files"] != manifest["files"]) {
                throw std::runtime_error(
                    "restored project hashes do not match the snapshot");
            }

            std::cout << json({
                             {"ok", true},
                             {"command", "restore"},
                             {"projectKind", project_kind},
                             {"project", fs::absolute(project).string()},
                             {"snapshot", fs::absolute(root).string()},
                             {"rescue", fs::absolute(rescue).string()},
                             {"verifiedFiles", restored["fileCount"]},
                         }).dump(2)
                      << '\n';
            return 0;
        } catch (...) {
            if (moved) {
                std::error_code remove_error;
                fs::remove_all(project, remove_error);
                std::error_code rename_error;
                fs::rename(rescue, project, rename_error);
            }
            throw;
        }
    } catch (const std::exception& error) {
        return fail(std::string("Snapshot restore failed: ") + error.what());
    }
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        usage();
        return 2;
    }

    Arguments args;
    args.command = argv[1];

    for (int i = 2; i < argc; ++i) {
        const std::string option = argv[i];
        bool parsed = true;

        if (option == "--help") {
            usage();
            return 0;
        } else if (option == "--apply") {
            args.apply = true;
        } else if (option == "--in-place") {
            args.in_place = true;
        } else if (option == "--project") {
            parsed = read_argument(argc, argv, i, args.project);
        } else if (option == "--target") {
            parsed = read_argument(argc, argv, i, args.target);
        } else if (option == "--root") {
            parsed = read_argument(argc, argv, i, args.root);
        } else if (option == "--rescue") {
            parsed = read_argument(argc, argv, i, args.rescue);
        } else if (option == "--expect-fingerprint") {
            parsed = read_argument(
                argc, argv, i, args.expect_fingerprint);
        } else {
            return fail("Unknown option: " + option);
        }

        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    std::optional<eda_fixer::ProjectLock> project_lock;
    const bool snapshot_reads_project =
        args.command == "create" || args.command == "compare" ||
        args.command == "restore";
    if (snapshot_reads_project && !args.project.empty() &&
        !eda_fixer::project_lock_held_by_ancestor()) {
        const bool exclusive =
            args.command == "restore" || args.apply;
        project_lock.emplace(
            args.project,
            eda_fixer::default_project_lock_root(),
            exclusive ? "exclusive" : "shared",
            "snapshot:" + args.command,
            0.0);
        try {
            project_lock->acquire();
        } catch (const std::exception& error) {
            return fail(error.what());
        }
    }

    if (args.command == "create") {
        if (args.project.empty() || args.target.empty()) {
            usage();
            return 2;
        }
        return create_snapshot(args);
    }
    if (args.command == "verify") {
        if (args.root.empty()) {
            usage();
            return 2;
        }
        return verify_snapshot(args);
    }
    if (args.command == "compare") {
        if (args.project.empty() || args.root.empty()) {
            usage();
            return 2;
        }
        return compare_project(args);
    }
    if (args.command == "restore") {
        if (args.project.empty() || args.root.empty() ||
            args.rescue.empty()) {
            usage();
            return 2;
        }
        return restore_project(args);
    }

    usage();
    return 2;
}
