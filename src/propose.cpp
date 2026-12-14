#include <algorithm>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

#include "eda_api.hpp"
#include "llm_provider.hpp"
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
    std::string designator;
    std::string request;
    std::string model_name;
    bool list_models = false;
    bool compare_all = false;
    bool apply = false;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  propose --session ID --project-id ID \\\n"
        << "          --schematic NAME --page NAME \\\n"
        << "          --designator REF --request TEXT \\\n"
        << "          [--apply] [--cli PATH]\n";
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

json target_identity(const Arguments& args) {
    return {
        {"projectId", args.project_id},
        {"schematicName", args.schematic},
        {"pageName", args.page},
        {"designator", args.designator},
    };
}

bool source_ok(const json& response) {
    return response.value("ok", false) && response.contains("value") &&
           response["value"].is_object() &&
           response["value"].value("ok", false);
}

json parse_tool_arguments(const json& value) {
    if (value.is_object()) {
        return value;
    }
    if (value.is_string()) {
        return json::parse(value.get<std::string>());
    }
    throw std::runtime_error("tool arguments are not JSON");
}

void require_string(const json& value, const char* field) {
    if (!value.contains(field) || !value[field].is_string() ||
        value[field].get<std::string>().empty()) {
        throw std::runtime_error(std::string("plan field is missing: ") +
                                 field);
    }
}

json validate_plan(const json& plan, const Arguments& args,
                   const std::string& current_value) {
    for (const char* field :
         {"action", "schematicName", "pageName", "designator",
          "propertyName", "currentValue", "proposedValue", "reason"}) {
        require_string(plan, field);
    }

    if (plan["action"] != "set_property") {
        throw std::runtime_error("unsupported plan action");
    }
    if (plan["schematicName"] != args.schematic ||
        plan["pageName"] != args.page ||
        plan["designator"] != args.designator) {
        throw std::runtime_error("plan target does not match the request");
    }
    if (plan["propertyName"] != "Value") {
        throw std::runtime_error("only the Value property is supported");
    }
    if (plan["currentValue"] != current_value) {
        throw std::runtime_error("plan currentValue is stale");
    }
    if (plan["proposedValue"] == current_value) {
        throw std::runtime_error("plan does not change the value");
    }

    return plan;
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
        if (option == "--list-models") {
            args.list_models = true;
            continue;
        }
        if (option == "--compare-all") {
            args.compare_all = true;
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
        } else if (option == "--designator") {
            parsed = read_argument(argc, argv, i, args.designator);
        } else if (option == "--request") {
            parsed = read_argument(argc, argv, i, args.request);
        } else if (option == "--model") {
            parsed = read_argument(argc, argv, i, args.model_name);
        } else {
            return fail("Unknown option: " + option);
        }

        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    std::vector<eda_fixer::LlmModelConfig> model_configs;
    eda_fixer::LlmModelConfig model_config;
    try {
        model_configs = eda_fixer::load_llm_models();
        model_config = eda_fixer::find_llm_model(
            model_configs, args.model_name);
    } catch (const std::exception& error) {
        return fail(std::string("Model configuration failed: ") +
                    error.what());
    }

    if (args.list_models) {
        json models = json::array();
        for (const auto& model : model_configs) {
            models.push_back({
                {"name", model.name},
                {"baseUrl", model.base_url},
                {"model", model.model},
                {"apiKeyEnv", model.api_key_env},
            });
        }
        std::cout << json({
                         {"ok", true},
                         {"models", models},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    if (args.session.empty() || args.project_id.empty() ||
        args.schematic.empty() || args.page.empty() ||
        args.designator.empty() || args.request.empty()) {
        usage();
        return 2;
    }

    const eda_fixer::EdaCli eda(args.cli, args.session);
    const json identity = target_identity(args);

    const std::string get_code =
        "const identity = " + identity.dump() +
        "; const result = "
        "await eda.sch_SourcePrimitiveComponent.get(identity); "
        "return result;";

    const auto component_response = eda.invoke(get_code);
    if (!source_ok(component_response.body)) {
        if (component_response.body.is_null()) {
            std::cerr << component_response.error << '\n'
                      << component_response.raw << '\n';
        } else {
            std::cerr << component_response.body.dump(2) << '\n';
        }
        return fail("Failed to read the target component");
    }

    const json component = component_response.body["value"]["value"];
    const json properties = component.value("properties", json::object());
    const std::string current_value =
        properties.value("Value", std::string{});
    if (current_value.empty()) {
        return fail("Target component has no Value property");
    }

    const json tool = {
        {"type", "function"},
        {"function",
         {
             {"name", "propose_repair"},
             {"description",
              "Propose exactly one safe schematic property repair. Never "
              "invent a target or claim that the repair was applied."},
             {"parameters",
              {
                  {"type", "object"},
                  {"additionalProperties", false},
                  {"properties",
                   {
                       {"action",
                        {{"type", "string"},
                         {"enum", json::array({"set_property"})}}},
                       {"schematicName", {{"type", "string"}}},
                       {"pageName", {{"type", "string"}}},
                       {"designator", {{"type", "string"}}},
                       {"propertyName",
                        {{"type", "string"},
                         {"enum", json::array({"Value"})}}},
                       {"currentValue", {{"type", "string"}}},
                       {"proposedValue", {{"type", "string"}}},
                       {"reason", {{"type", "string"}}},
                   }},
                  {"required",
                   json::array({"action", "schematicName", "pageName",
                                "designator", "propertyName",
                                "currentValue", "proposedValue", "reason"})},
              }},
         }},
    };

    const json user_context = {
        {"request", args.request},
        {"target",
         {
             {"schematicName", args.schematic},
             {"pageName", args.page},
             {"designator", args.designator},
             {"propertyName", "Value"},
             {"currentValue", current_value},
         }},
    };

    const json request_body = {
        {"model", model_config.model},
        {"temperature", 0},
        {"messages",
         json::array({
             {{"role", "system"},
              {"content",
               "You are an EDA repair planner. Call propose_repair exactly "
               "once. Preserve the supplied target and copy currentValue "
               "exactly. The proposedValue must be the exact value requested "
               "by the user. Do not modify files or claim execution. "
                 "Write the reason field in Simplified Chinese."}},
             {{"role", "user"}, {"content", user_context.dump()}},
         })},
        {"tools", json::array({tool})},
        {"tool_choice",
         {
             {"type", "function"},
             {"function", {{"name", "propose_repair"}}},
         }},
    };

    if (args.compare_all) {
        if (args.apply) {
            return fail("--compare-all cannot be combined with --apply");
        }

        json comparisons = json::array();
        for (const auto& candidate : model_configs) {
            json item = {
                {"name", candidate.name},
                {"model", candidate.model},
                {"baseUrl", candidate.base_url},
            };
            try {
                json candidate_request = request_body;
                candidate_request["model"] = candidate.model;
                const auto result =
                    eda_fixer::post_chat_completion(
                        candidate, candidate_request);
                item["durationMs"] = result.duration_ms;
                if (!result.ok) {
                    item["ok"] = false;
                    item["error"] = result.error;
                    comparisons.push_back(std::move(item));
                    continue;
                }
                if (!result.body.contains("choices") ||
                    !result.body["choices"].is_array() ||
                    result.body["choices"].empty()) {
                    item["ok"] = false;
                    item["error"] = "response has no choices";
                    comparisons.push_back(std::move(item));
                    continue;
                }
                const json& message =
                    result.body["choices"][0]["message"];
                if (!message.contains("tool_calls") ||
                    !message["tool_calls"].is_array() ||
                    message["tool_calls"].empty()) {
                    item["ok"] = false;
                    item["error"] = "no tool call returned";
                    comparisons.push_back(std::move(item));
                    continue;
                }
                const json& call = message["tool_calls"][0];
                if (call["function"].value("name", "") !=
                    "propose_repair") {
                    item["ok"] = false;
                    item["error"] = "unexpected function";
                    comparisons.push_back(std::move(item));
                    continue;
                }
                item["plan"] = validate_plan(
                    parse_tool_arguments(
                        call["function"]["arguments"]),
                    args, current_value);
                item["ok"] = true;
            } catch (const std::exception& error) {
                item["ok"] = false;
                item["error"] = error.what();
            }
            comparisons.push_back(std::move(item));
        }

        std::cout << json({
                         {"ok", true},
                         {"mode", "comparison"},
                         {"request", user_context},
                         {"models", comparisons},
                     }).dump(2)
                  << '\n';
        return 0;
    }

    const auto llm_result =
        eda_fixer::post_chat_completion(model_config, request_body);
    if (!llm_result.ok) {
        if (!llm_result.raw.empty()) {
            std::cerr << llm_result.raw << '\n';
        }
        return fail(model_config.name + " request failed: " +
                    llm_result.error);
    }

    try {
        const json& response_json = llm_result.body;
        if (!response_json.contains("choices") ||
            !response_json["choices"].is_array() ||
            response_json["choices"].empty()) {
            return fail(model_config.name + " response has no choices");
        }

        const json& message = response_json["choices"][0]["message"];
        if (!message.contains("tool_calls") ||
            !message["tool_calls"].is_array() ||
            message["tool_calls"].empty()) {
            return fail(model_config.name + " did not return a tool call");
        }

        const json& call = message["tool_calls"][0];
        if (call["function"].value("name", "") != "propose_repair") {
            return fail(model_config.name + " called an unexpected function");
        }

        const json plan =
            validate_plan(parse_tool_arguments(call["function"]["arguments"]),
                          args, current_value);

        if (!args.apply) {
            std::cout << json({
                             {"ok", true},
                             {"mode", "proposal-only"},
                             {"plan", plan},
                         }).dump(2)
                      << '\n';
            return 0;
        }

        if (!component.contains("primitiveId") ||
            !component["primitiveId"].is_string()) {
            return fail("Target component has no primitiveId");
        }

        const std::vector<std::string> reserved = {
            "Symbol",      "SymbolName", "Device",    "DeviceName",
            "Devices",     "Footprint",  "FootprintName", "Footprints",
            "Unique ID",
        };

        json writable = json::object();
        for (auto it = properties.begin(); it != properties.end(); ++it) {
            if (std::find(reserved.begin(), reserved.end(), it.key()) ==
                reserved.end()) {
                writable[it.key()] = it.value();
            }
        }
        writable["Value"] = plan["proposedValue"];

        json update = identity;
        update["primitiveId"] = component["primitiveId"];
        update["properties"] = writable;

        const std::string update_code =
            "const request = " + update.dump() +
            "; const updated = "
            "await eda.sch_SourcePrimitiveComponent.update(request); "
            "if (!updated.ok) return { updated }; "
            "const persisted = "
            "await eda.sch_SourceDocument.waitForPersistReady({"
            "projectId: request.projectId, timeoutMs: 30000 }); "
            "const after = await eda.sch_SourcePrimitiveComponent.get({"
            "projectId: request.projectId, "
            "schematicName: request.schematicName, "
            "pageName: request.pageName, designator: " +
            json(args.designator).dump() +
            "}); "
            "const afterValue = after && after.ok && after.value ? "
            "after.value.properties.Value : null; "
            "return { updated, persisted, afterValue };";

        const auto write_response = eda.invoke(update_code);
        if (!write_response.ok || !write_response.body.contains("value") ||
            !write_response.body["value"].is_object()) {
            std::cerr << write_response.body.dump(2) << '\n';
            return fail("Failed to execute the repair plan");
        }

        const json& applied = write_response.body["value"];
        if (!applied.contains("updated") ||
            !applied["updated"].value("ok", false) ||
            !applied.contains("persisted") ||
            !applied["persisted"].value("ok", false) ||
            !applied.contains("afterValue") ||
            applied["afterValue"] != plan["proposedValue"]) {
            std::cerr << applied.dump(2) << '\n';
            return fail("Repair verification failed");
        }

        std::cout << json({
                         {"ok", true},
                         {"mode", "applied"},
                         {"plan", plan},
                         {"applied", applied},
                     }).dump(2)
                  << '\n';
        return 0;
    } catch (const std::exception& error) {
        return fail(std::string("Invalid repair plan: ") + error.what());
    }
}
