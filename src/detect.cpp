#include <cmath>
#include <cstdlib>
#include <algorithm>
#include <cctype>
#include <initializer_list>
#include <iostream>
#include <map>
#include <regex>
#include <set>
#include <sstream>
#include <string>
#include <vector>

#include "eda_api.hpp"
#include "eda_cli.hpp"
#include "drc_fingerprint.hpp"
#include "json.hpp"
#include "policy.hpp"
#include "rules_config.hpp"
#include "safety_clearance.hpp"
#include "device_semantics.hpp"
#include "diff_pair_semantics.hpp"

namespace {

using json = nlohmann::json;

struct Arguments {
    std::string cli = eda_fixer::default_eda_cli();
    std::string session;
    std::string project_id;
    std::string schematic;
    std::string page;
    bool skip_drc = false;
    int pcb_index = 0;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  detect --session ID --project-id ID \\\n"
        << "         --schematic NAME --page NAME \\\n"
        << "         [--skip-drc] [--pcb-index N] [--cli PATH]\n";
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
        name.find("VBUS") != std::string::npos ||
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

bool has_designator_prefix(
    const std::string& designator,
    const std::string& prefix) {
    if (designator.size() <= prefix.size()) {
        return false;
    }
    for (std::size_t i = 0; i < prefix.size(); ++i) {
        if (std::toupper(
                static_cast<unsigned char>(designator[i])) !=
            std::toupper(
                static_cast<unsigned char>(prefix[i]))) {
            return false;
        }
    }
    return std::isdigit(
        static_cast<unsigned char>(designator[prefix.size()])) != 0;
}

bool is_capacitor(const std::string& designator,
                  const std::string& device_name) {
    std::string text = designator + " " + device_name;
    std::transform(text.begin(), text.end(), text.begin(),
                   [](unsigned char ch) {
                       return static_cast<char>(std::tolower(ch));
                   });
    return text.find("capacitor") != std::string::npos ||
           text.find("cap_") != std::string::npos ||
           has_designator_prefix(designator, "C");
}

bool is_resistor(const std::string& designator,
                 const std::string& device_name) {
    std::string text = designator + " " + device_name;
    std::transform(
        text.begin(), text.end(), text.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
    return text.find("resistor") != std::string::npos ||
           has_designator_prefix(designator, "R");
}

bool property_is_true(const json& properties,
                       const std::string& key) {
    if (!properties.is_object() || !properties.contains(key)) {
        return false;
    }
    const json& value = properties[key];
    if (value.is_boolean()) {
        return value.get<bool>();
    }
    if (value.is_number_integer()) {
        return value.get<long long>() != 0;
    }
    if (!value.is_string()) {
        return false;
    }
    std::string text = value.get<std::string>();
    std::transform(
        text.begin(), text.end(), text.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
    return text == "true" || text == "1" ||
           text == "yes" || text == "dnp" ||
           text == "reserved";
}

bool reserved_component(const json& properties) {
    for (const char* key : {
             "IsReserved", "Reserved", "DNP",
             "DoNotPopulate", "NoConnect",
             "ExcludeFromBoard", "IsTestPoint"}) {
        if (property_is_true(properties, key)) {
            return true;
        }
    }
    return false;
}

std::string trim_identity_text(std::string value) {
    const auto first = std::find_if(
        value.begin(), value.end(),
        [](unsigned char ch) { return !std::isspace(ch); });
    value.erase(value.begin(), first);
    const auto last = std::find_if(
        value.rbegin(), value.rend(),
        [](unsigned char ch) { return !std::isspace(ch); });
    value.erase(last.base(), value.end());
    return value;
}

bool meaningful_component_identity(const std::string& raw_value) {
    const std::string value = trim_identity_text(raw_value);
    if (value.empty()) {
        return false;
    }
    std::string lower = value;
    std::transform(
        lower.begin(), lower.end(), lower.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
    static const std::set<std::string> placeholders = {
        "-", "--", "?", "n/a", "na", "none", "null",
        "undefined", "unknown", "value"};
    if (placeholders.count(lower) != 0) {
        return false;
    }
    if (lower.front() == '{' ||
        (lower.front() == '=' && lower.find('{') != std::string::npos)) {
        return false;
    }
    return true;
}

std::string property_identity_text(const json& properties,
                                   const std::string& key) {
    if (!properties.is_object() || !properties.contains(key)) {
        return {};
    }
    const json& value = properties[key];
    if (value.is_string()) {
        return value.get<std::string>();
    }
    if (value.is_number() || value.is_boolean()) {
        return value.dump();
    }
    return {};
}

bool has_component_identity(const std::string& component_name,
                            const json& properties) {
    if (meaningful_component_identity(component_name)) {
        return true;
    }
    for (const char* key : {
             "Device", "Name", "Manufacturer Part",
             "LCSC Part Name", "Supplier Part",
             "Resistance", "Capacitance"}) {
        if (meaningful_component_identity(
                property_identity_text(properties, key))) {
            return true;
        }
    }
    return false;
}

std::string lowercase_ascii(std::string value) {
    std::transform(
        value.begin(), value.end(), value.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
    return value;
}

std::string net_class_code(const std::string& net) {
    if (net.empty()) {
        return "no-net";
    }
    if (is_ground_net(net)) {
        return "ground";
    }
    if (is_power_net(net)) {
        return "power";
    }
    return "signal";
}

void annotate_via_in_pad_intent(json& item, const json& finding) {
    const int via_count = finding.value("viaCount", 1);
    const std::string pattern =
        finding.value("viaPattern", via_count > 1 ? "array" : "single");
    const std::string net =
        finding.value("padNet", std::string{});
    const std::string net_class =
        finding.value("netClass", net_class_code(net));

    bool large_pad = false;
    if (finding.contains("padShape") &&
        finding["padShape"].is_array() &&
        finding["padShape"].size() >= 3 &&
        finding["padShape"][1].is_number() &&
        finding["padShape"][2].is_number()) {
        large_pad =
            finding["padShape"][1].get<double>() >= 80.0 &&
            finding["padShape"][2].get<double>() >= 80.0;
    }

    const std::string designator =
        finding.value("padDesignator", std::string{});
    const std::string component_name =
        finding.value("padComponentName", std::string{});
    const std::string lower_name = lowercase_ascii(component_name);

    std::string upper_designator = designator;
    std::transform(
        upper_designator.begin(), upper_designator.end(),
        upper_designator.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::toupper(ch));
        });

    const bool capacitor_component =
        is_capacitor(designator, component_name);
    const bool active_component =
        has_designator_prefix(upper_designator, "U") ||
        has_designator_prefix(upper_designator, "IC") ||
        has_designator_prefix(upper_designator, "Q") ||
        has_designator_prefix(upper_designator, "SW") ||
        lower_name.find("stm32") != std::string::npos ||
        lower_name.find("esp32") != std::string::npos ||
        lower_name.find("ch224") != std::string::npos ||
        lower_name.find("ch910") != std::string::npos;
    const bool connector_component =
        has_designator_prefix(upper_designator, "CN") ||
        has_designator_prefix(upper_designator, "USB") ||
        has_designator_prefix(upper_designator, "J") ||
        has_designator_prefix(upper_designator, "XP") ||
        lower_name.find("connector") != std::string::npos ||
        lower_name.find("header") != std::string::npos;

    std::string component_class = "unknown";
    if (capacitor_component) {
        component_class = "capacitor";
    } else if (active_component) {
        component_class = "active-device";
    } else if (connector_component) {
        component_class = "connector";
    } else if (
        has_designator_prefix(upper_designator, "R") ||
        has_designator_prefix(upper_designator, "L") ||
        has_designator_prefix(upper_designator, "D")) {
        component_class = "passive-device";
    }

    std::string intent = "unclassified_via_in_pad";
    std::string confidence = "low";
    json alternatives = json::array();

    const auto set_intent = [&](
        const std::string& value,
        const std::string& conf,
        std::initializer_list<const char*> alts) {
        intent = value;
        confidence = conf;
        alternatives = json::array();
        for (const char* alt : alts) {
            alternatives.push_back(alt);
        }
    };

    if (capacitor_component && net_class == "ground" &&
        via_count >= 2) {
        set_intent(
            "capacitor_ground_return_array",
            via_count >= 4 ? "high" : "medium",
            {"low_impedance_ground_return",
             "thermal_reinforcement",
             "ground_stitching_array"});
    } else if (capacitor_component && net_class == "ground") {
        set_intent(
            "capacitor_ground_return_via",
            "medium",
            {"local_return_path",
             "low_inductance_decoupling",
             "accidental_via_in_pad"});
    } else if (capacitor_component && net_class == "power" &&
               via_count >= 2) {
        set_intent(
            "capacitor_power_current_array",
            "high",
            {"low_impedance_power_transition",
             "current_capacity_array",
             "thermal_transition"});
    } else if (capacitor_component && net_class == "power") {
        set_intent(
            "capacitor_power_transition_via",
            "medium",
            {"local_power_transition",
             "low_inductance_decoupling",
             "accidental_via_in_pad"});
    } else if (active_component && net_class == "ground" &&
               via_count >= 2 && large_pad) {
        set_intent(
            "active_device_ground_thermal_array",
            "high",
            {"thermal_reinforcement",
             "current_capacity_array",
             "ground_stitching_array"});
    } else if (active_component && net_class == "ground" &&
               via_count >= 2) {
        set_intent(
            "active_device_ground_array",
            "medium",
            {"ground_thermal_array",
             "current_capacity_array",
             "ground_stitching_array"});
    } else if (active_component && net_class == "ground") {
        set_intent(
            "active_device_ground_connection",
            "medium",
            {"local_return_path",
             "test_or_debug_connection",
             "accidental_via_in_pad"});
    } else if (active_component && net_class == "power" &&
               via_count >= 2) {
        set_intent(
            "active_device_power_current_array",
            large_pad ? "high" : "medium",
            {"power_current_capacity_array",
             "thermal_transition",
             "power_transition_array"});
    } else if (active_component && net_class == "power") {
        set_intent(
            "active_device_power_transition",
            "medium",
            {"local_power_transition",
             "current_path_transition",
             "accidental_via_in_pad"});
    } else if (connector_component && net_class == "power" &&
               via_count >= 2) {
        set_intent(
            "connector_power_current_array",
            "high",
            {"current_sharing_array",
             "thermal_transition",
             "connector_power_distribution"});
    } else if (connector_component && net_class == "power") {
        set_intent(
            "connector_power_transition",
            "medium",
            {"current_path_transition",
             "local_power_transition",
             "accidental_via_in_pad"});
    } else if (net_class == "ground" && via_count >= 2 && large_pad) {
        set_intent(
            "ground_thermal_or_current_array",
            "high",
            {"ground_stitching_array",
             "mechanical_or_thermal_reinforcement"});
    } else if (net_class == "ground" && via_count >= 2) {
        set_intent(
            "ground_multi_via_array",
            "medium",
            {"ground_thermal_array",
             "current_capacity_array"});
    } else if (net_class == "power" && via_count >= 2) {
        set_intent(
            "power_current_capacity_array",
            "medium",
            {"power_thermal_array",
             "power_transition_array"});
    } else if (net_class == "signal" && via_count >= 2) {
        set_intent(
            "signal_via_array",
            "low",
            {"signal_stitching_array",
             "escape_routing_array"});
    } else if (net_class == "ground") {
        set_intent(
            "ground_single_via_connection",
            "medium",
            {"local_return_path",
             "accidental_via_in_pad"});
    } else if (net_class == "power") {
        set_intent(
            "power_single_via_connection",
            "medium",
            {"local_power_transition",
             "accidental_via_in_pad"});
    } else if (net_class == "signal") {
        set_intent(
            "signal_layer_transition",
            "medium",
            {"escape_routing_via",
             "accidental_via_in_pad"});
    } else {
        set_intent(
            "unassigned_via_in_pad",
            "low",
            {"test_structure",
             "unfinished_routing",
             "manufacturing_artifact"});
    }

    item["category"] = "process-risk";
    item["inferredIntent"] = intent;
    item["intentConfidence"] = confidence;
    item["alternativeIntents"] = alternatives;
    item["intentEvidence"] = {
        {"viaPattern", pattern},
        {"viaCount", via_count},
        {"net", net},
        {"netClass", net_class},
        {"largePad", large_pad},
        {"componentClass", component_class},
        {"padDesignator",
         finding.value("padDesignator", std::string{})},
        {"padNumber", finding.value("padNumber", std::string{})},
        {"padShape", finding.value("padShape", json::array())},
    };
    item["manualReviewRequired"] = true;
}

void annotate_orphan_intent(json& item, const json& finding) {
    const std::string designator =
        finding.value("designator", std::string{});
    const std::string component_name =
        finding.value("componentName", std::string{});
    const std::string lower_name = lowercase_ascii(component_name);
    std::string upper_designator = designator;
    std::transform(
        upper_designator.begin(), upper_designator.end(),
        upper_designator.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::toupper(ch));
        });

    const int pad_count = finding.value("padCount", 0);
    const int net_count = finding.value("netCount", 0);
    const json nets =
        finding.value("nets", json::array());

    bool grounded = false;
    bool powered = false;
    for (const json& net : nets) {
        if (!net.is_string()) {
            continue;
        }
        const std::string net_name = net.get<std::string>();
        grounded = grounded || is_ground_net(net_name);
        powered = powered || is_power_net(net_name);
    }

    const bool test_or_mechanical =
        has_designator_prefix(upper_designator, "TP") ||
        has_designator_prefix(upper_designator, "MH") ||
        has_designator_prefix(upper_designator, "H") ||
        lower_name.find("mount") != std::string::npos ||
        lower_name.find("test point") != std::string::npos ||
        lower_name.find("testpoint") != std::string::npos;

    std::string intent = "unmatched_electrical_footprint";
    std::string confidence = "medium";
    json alternatives = json::array({
        "schematic_pcb_sync_missing",
        "board_variant"});

    if (pad_count == 0) {
        intent = "padless_mechanical_or_graphic_footprint";
        confidence = "medium";
        alternatives = json::array({
            "mounting_or_mechanical_part",
            "unfinished_footprint"});
    } else if (test_or_mechanical) {
        intent = "test_point_or_mechanical_structure";
        confidence = "medium";
        alternatives = json::array({
            "intentional_non_bom_part",
            "schematic_pcb_sync_missing"});
    } else if (net_count == 0) {
        intent = "unconnected_or_unpopulated_footprint";
        confidence = "medium";
        alternatives = json::array({
            "DNP_or_reserved_part",
            "mechanical_placeholder",
            "schematic_pcb_sync_missing"});
    } else if (is_capacitor(designator, component_name) && grounded) {
        intent = "ground_referenced_capacitor";
        confidence = "high";
        alternatives = json::array({
            "decoupling_capacitor",
            "bulk_or_filter_capacitor",
            "layout_added_decoupling",
            "schematic_pcb_sync_missing",
            "board_variant"});
    } else if (is_capacitor(designator, component_name) && powered) {
        intent = "power_path_capacitor";
        confidence = "medium";
        alternatives = json::array({
            "bulk_or_filter_capacitor",
            "schematic_pcb_sync_missing",
            "board_variant"});
    } else if (net_count >= 2) {
        intent = "functional_component_not_in_schematic";
        confidence = "high";
        alternatives = json::array({
            "schematic_pcb_sync_missing",
            "pcb_variant_with_extra_component"});
    }

    item["category"] = "design-consistency";
    item["inferredIntent"] = intent;
    item["intentConfidence"] = confidence;
    item["alternativeIntents"] = alternatives;
    item["intentEvidence"] = {
        {"designator", designator},
        {"componentName", component_name},
        {"padCount", pad_count},
        {"netCount", net_count},
        {"nets", nets},
        {"grounded", grounded},
        {"powered", powered},
    };
    item["manualReviewRequired"] = true;
}

double parse_capacitance_uf(const std::string& raw);

void annotate_decoupling_placement_intent(
    json& item, const json& evidence) {
    double capacitance_uf =
        evidence.value("nearestCapacitanceUf", -1.0);
    if (capacitance_uf < 0.0) {
        capacitance_uf = parse_capacitance_uf(
            evidence.value("nearestCapacitorValue", std::string{}));
    }

    const double distance_mm =
        evidence.value("distanceMm", -1.0);
    const double radius_mm =
        evidence.value("radiusMm", -1.0);

    std::string intent = "decoupling_requirement_unknown";
    std::string confidence = "low";
    json alternatives = json::array();

    if (capacitance_uf > 0.0 && capacitance_uf <= 0.12) {
        intent = "high_frequency_local_decoupling";
        confidence = "high";
        alternatives = json::array({
            "high_frequency_bypass",
            "local_transient_return",
            "shared_power_rail_bypass"});
    } else if (capacitance_uf > 0.12 && capacitance_uf <= 1.2) {
        intent = "local_bypass_decoupling";
        confidence = "high";
        alternatives = json::array({
            "local_bypass",
            "transient_support",
            "shared_power_rail_bypass"});
    } else if (capacitance_uf > 1.2 && capacitance_uf <= 20.0) {
        intent = "bulk_or_transient_decoupling";
        confidence = "medium";
        alternatives = json::array({
            "bulk_energy_storage",
            "load_transient_support",
            "input_filter_capacitor"});
    }

    item["category"] = "design-consistency";
    item["inferredIntent"] = intent;
    item["intentConfidence"] = confidence;
    item["alternativeIntents"] = alternatives;
    item["intentEvidence"] = {
        {"nearestCapacitorValue",
         evidence.value("nearestCapacitorValue", std::string{})},
        {"nearestCapacitanceUf", capacitance_uf},
        {"distanceMm", distance_mm},
        {"radiusMm", radius_mm},
        {"consumer",
         evidence.value(
             "consumer", item.value("designator", std::string{}))},
        {"powerNet",
         evidence.value(
             "powerNet", evidence.value("net", std::string{}))},
    };
    item["manualReviewRequired"] = true;
}

void annotate_missing_decoupling_intent(json& item) {
    const json evidence =
        item.value("evidence", json::object());
    const std::string power_net =
        evidence.value("powerNet", std::string{});
    const std::string upper_net = [&]() {
        std::string value = power_net;
        std::transform(
            value.begin(), value.end(), value.begin(),
            [](unsigned char ch) {
                return static_cast<char>(std::toupper(ch));
            });
        return value;
    }();

    const bool input_or_battery_rail =
        upper_net.find("VBUS") != std::string::npos ||
        upper_net.find("VUSB") != std::string::npos ||
        upper_net.find("VBAT") != std::string::npos ||
        upper_net.find("VIN") != std::string::npos ||
        upper_net.find("DCIN") != std::string::npos;

    std::string intent = "power_rail_decoupling_missing";
    json alternatives = json::array({
        "shared_rail_capacitor_elsewhere",
        "bulk_storage_on_other_rail",
        "no_local_decoupling_required"});

    if (input_or_battery_rail) {
        intent = "power_input_decoupling_or_bulk_missing";
        alternatives = json::array({
            "input_filter_required",
            "bulk_energy_storage_required",
            "shared_input_capacitor_elsewhere"});
    }

    item["category"] = "design-consistency";
    item["inferredIntent"] = intent;
    item["intentConfidence"] = "medium";
    item["alternativeIntents"] = alternatives;
    item["intentEvidence"] = {
        {"powerNet", power_net},
        {"groundNets",
         evidence.value("groundNets", json::array())},
        {"capacitorBridgingPowerAndGround", false},
        {"inputOrBatteryRail", input_or_battery_rail},
    };
    item["manualReviewRequired"] = true;
}

bool intent_test_net(const std::string& raw_name) {
    std::string name = raw_name;
    std::transform(
        name.begin(), name.end(), name.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::toupper(ch));
        });
    return name == "NC" || name == "NOCONNECT" ||
           name == "DNC" || name.rfind("TEST", 0) == 0 ||
           name.find("_TEST_") != std::string::npos ||
           (name.size() >= 5 &&
            name.compare(name.size() - 5, 5, "_TEST") == 0) ||
           name.rfind("NC_", 0) == 0 ||
           (name.size() >= 3 &&
            name.compare(name.size() - 3, 3, "_NC") == 0);
}

json string_set_to_json(const std::set<std::string>& values) {
    json result = json::array();
    for (const std::string& value : values) {
        result.push_back(value);
    }
    return result;
}


std::string semantic_string(const json& object, const char* key,
                            const std::string& fallback = {}) {
    if (!object.is_object() || !object.contains(key) ||
        !object[key].is_string()) {
        return fallback;
    }
    return object[key].get<std::string>();
}

std::string clearance_text(const json& object,
                           const char* key) {
    if (!object.is_object() || !object.contains(key)) {
        return {};
    }
    const json& value = object[key];
    if (value.is_string()) {
        return value.get<std::string>();
    }
    if (value.is_number() || value.is_boolean()) {
        return value.dump();
    }
    return {};
}

double clearance_number(const json& object,
                        const char* key,
                        double fallback = 0.0) {
    if (!object.is_object() || !object.contains(key) ||
        !object[key].is_number()) {
        return fallback;
    }
    return object[key].get<double>();
}

bool semantic_flag(const json& object, const char* key) {
    if (!object.is_object() || !object.contains(key)) {
        return false;
    }
    if (object[key].is_boolean()) return object[key].get<bool>();
    return object[key].is_string() &&
           object[key].get<std::string>() == "true";
}

std::string semantic_pin_type(const json& pin) {
    for (const char* key : {"pinType", "electricalType",
                            "pinElectricalType"}) {
        std::string type = semantic_string(pin, key);
        if (!type.empty()) {
            std::transform(
                type.begin(), type.end(), type.begin(),
                [](unsigned char ch) {
                    return static_cast<char>(std::tolower(ch));
                });
            return type;
        }
    }
    return {};
}

double parse_capacitance_uf(const std::string& raw) {
    std::string text = raw;
    text.erase(
        std::remove_if(
            text.begin(), text.end(),
            [](unsigned char ch) {
                return std::isspace(ch) != 0;
            }),
        text.end());
    std::transform(
        text.begin(), text.end(), text.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
    if (text.empty()) {
        return -1.0;
    }

    char* end = nullptr;
    const double number = std::strtod(text.c_str(), &end);
    if (end == text.c_str()) {
        return -1.0;
    }

    std::string suffix =
        text.substr(static_cast<std::size_t>(end - text.c_str()));
    if (suffix.rfind("uf", 0) == 0 || suffix == "u") {
        return number;
    }
    if (suffix.rfind("nf", 0) == 0 || suffix == "n") {
        return number * 0.001;
    }
    if (suffix.rfind("pf", 0) == 0 || suffix == "p") {
        return number * 0.000001;
    }
    return -1.0;
}

double semantic_coordinate(const json& object, const char* key) {
    if (!object.is_object() || !object.contains(key) ||
        !object[key].is_number()) {
        return 0.0;
    }
    return object[key].get<double>();
}

std::string known_component_pin_type(
    const std::string& component_name,
    const std::string& pin_number) {
    std::string component = component_name;
    std::transform(
        component.begin(), component.end(), component.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });

    if (component.find("74hc138") == std::string::npos) {
        return {};
    }

    if (pin_number == "1" || pin_number == "2" ||
        pin_number == "3" || pin_number == "4" ||
        pin_number == "5" || pin_number == "6") {
        return "input";
    }
    if (pin_number == "7" || pin_number == "9" ||
        pin_number == "10" || pin_number == "11" ||
        pin_number == "12" || pin_number == "13" ||
        pin_number == "14" || pin_number == "15") {
        return "output";
    }
    if (pin_number == "8") {
        return "ground";
    }
    if (pin_number == "16") {
        return "power";
    }
    return {};
}

bool semantic_output(const std::string& type) {
    return type == "output";
}

bool semantic_component_power_source(
    const std::string& raw_name) {
    std::string name = raw_name;
    std::transform(
        name.begin(), name.end(), name.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
    return name.find("sc8815") != std::string::npos ||
           name.find("mp2451") != std::string::npos ||
           name.find("sw2305") != std::string::npos ||
           name.find("typec-") != std::string::npos ||
           name.find("xt30") != std::string::npos ||
           name.find("swpa") != std::string::npos ||
           name.find("fxl") != std::string::npos;
}

bool semantic_power_source(const std::string& type,
                           const std::string& name) {
    if (type.find("power") != std::string::npos ||
        type == "source" || type == "pwr_flag" ||
        type == "power flag") {
        return true;
    }
    std::string lower_name = name;
    std::transform(
        lower_name.begin(), lower_name.end(), lower_name.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
    return lower_name.find("power-") == 0 ||
           lower_name.find("pwr-") == 0;
}

std::string semantic_fingerprint(
    const std::string& rule, const std::string& net,
    const std::vector<std::string>& pins) {
    std::set<std::string> sorted(pins.begin(), pins.end());
    std::ostringstream output;
    output << "rule=" << rule << "|net=" << net << "|pins=";
    bool first = true;
    for (const std::string& pin : sorted) {
        if (!first) output << ",";
        output << pin;
        first = false;
    }
    return output.str();
}

eda_fixer::ClearanceCopperObject clearance_object_from_json(
    const json& value) {
    eda_fixer::ClearanceCopperObject object;
    object.kind = clearance_text(value, "kind");
    object.primitive_id =
        clearance_text(value, "primitiveId");
    object.net = clearance_text(value, "net");
    object.layer = clearance_text(value, "layer");
    object.designator =
        clearance_text(value, "designator");
    object.component_name =
        clearance_text(value, "componentName");
    object.pad_number =
        clearance_text(value, "padNumber");
    object.pad_shape =
        clearance_text(value, "padShape");
    object.x_mil = clearance_number(value, "xMil");
    object.y_mil = clearance_number(value, "yMil");
    object.x2_mil = clearance_number(value, "x2Mil");
    object.y2_mil = clearance_number(value, "y2Mil");
    object.width_mil = clearance_number(value, "widthMil");
    object.height_mil =
        clearance_number(value, "heightMil");
    object.rotation_deg =
        clearance_number(value, "rotationDeg");
    object.pad_corner_round =
        clearance_number(value, "padCornerRound");
    const double pad_sides =
        clearance_number(value, "padSides");
    object.pad_sides =
        pad_sides > 0.0 && std::isfinite(pad_sides)
            ? static_cast<int>(pad_sides)
            : 0;
    object.arc_angle_deg =
        clearance_number(value, "arcAngleDeg");
    object.pour_id =
        clearance_text(value, "pourId");
    object.stroke_width_mil =
        clearance_number(value, "strokeWidthMil");
    object.geometry_quality =
        clearance_text(value, "geometryQuality");
    if (value.contains("rings") &&
        value["rings"].is_array()) {
        for (const json& ring_value :
             value["rings"]) {
            if (!ring_value.is_array()) {
                continue;
            }
            std::vector<eda_fixer::ClearancePoint> ring;
            for (const json& point_value :
                 ring_value) {
                if (!point_value.is_object()) {
                    continue;
                }
                eda_fixer::ClearancePoint point;
                point.x_mil =
                    clearance_number(point_value, "x");
                point.y_mil =
                    clearance_number(point_value, "y");
                if (std::isfinite(point.x_mil) &&
                    std::isfinite(point.y_mil)) {
                    ring.push_back(point);
                }
            }
            if (!ring.empty()) {
                object.pour_rings.push_back(
                    std::move(ring));
            }
        }
    }
    if (value.contains("strokePaths") &&
        value["strokePaths"].is_array()) {
        for (const json& path_value :
             value["strokePaths"]) {
            if (!path_value.is_array()) {
                continue;
            }
            std::vector<eda_fixer::ClearancePoint> path;
            for (const json& point_value : path_value) {
                if (!point_value.is_object()) {
                    continue;
                }
                eda_fixer::ClearancePoint point;
                point.x_mil =
                    clearance_number(point_value, "x");
                point.y_mil =
                    clearance_number(point_value, "y");
                if (std::isfinite(point.x_mil) &&
                    std::isfinite(point.y_mil)) {
                    path.push_back(point);
                }
            }
            if (path.size() >= 2) {
                object.stroke_paths.push_back(std::move(path));
            }
        }
    }
    return object;
}

json clearance_object_evidence(
    const eda_fixer::ClearanceCopperObject& object) {
    json evidence = {
        {"kind", object.kind},
        {"primitiveId", object.primitive_id},
        {"net", object.net},
        {"layer", object.layer},
        {"designator", object.designator},
        {"padNumber", object.pad_number},
        {"padShape", object.pad_shape},
        {"xMil", object.x_mil},
        {"yMil", object.y_mil},
        {"widthMil", object.width_mil},
        {"heightMil", object.height_mil},
        {"rotationDeg", object.rotation_deg},
        {"padCornerRound", object.pad_corner_round},
        {"padSides", object.pad_sides},
    };
    if (object.kind == "Track" ||
        object.kind == "Arc") {
        evidence["endXMil"] = object.x2_mil;
        evidence["endYMil"] = object.y2_mil;
    }
    if (object.kind == "Arc") {
        evidence["arcAngleDeg"] = object.arc_angle_deg;
    }
    if (object.kind == "Pour") {
        evidence["pourId"] = object.pour_id;
        evidence["pourRingCount"] =
            object.pour_rings.size();
        std::size_t boundary_point_count = 0;
        for (const auto& ring : object.pour_rings) {
            boundary_point_count += ring.size();
        }
        evidence["pourBoundaryPointCount"] =
            boundary_point_count;
    }
    if (!object.geometry_quality.empty()) {
        evidence["geometryQuality"] =
            object.geometry_quality;
    }
    if (object.stroke_width_mil > 0.0) {
        evidence["strokeWidthMil"] =
            object.stroke_width_mil;
    }
    if (!object.stroke_paths.empty()) {
        std::size_t stroke_point_count = 0;
        for (const auto& path : object.stroke_paths) {
            stroke_point_count += path.size();
        }
        evidence["strokePathCount"] =
            object.stroke_paths.size();
        evidence["strokePointCount"] =
            stroke_point_count;
    }
    bool has_bounds = false;
    double min_x = 0.0;
    double min_y = 0.0;
    double max_x = 0.0;
    double max_y = 0.0;
    const auto include_bounds =
        [&](double x, double y, double margin) {
            if (!std::isfinite(x) || !std::isfinite(y) ||
                !std::isfinite(margin)) {
                return;
            }
            const double left = x - margin;
            const double right = x + margin;
            const double bottom = y - margin;
            const double top = y + margin;
            if (!has_bounds) {
                min_x = left;
                max_x = right;
                min_y = bottom;
                max_y = top;
                has_bounds = true;
                return;
            }
            min_x = std::min(min_x, left);
            max_x = std::max(max_x, right);
            min_y = std::min(min_y, bottom);
            max_y = std::max(max_y, top);
        };
    if (object.kind == "Track" || object.kind == "Arc") {
        const double margin = std::max(0.0, object.width_mil / 2.0);
        include_bounds(object.x_mil, object.y_mil, margin);
        include_bounds(object.x2_mil, object.y2_mil, margin);
    } else if (object.kind == "Via") {
        include_bounds(
            object.x_mil, object.y_mil,
            std::max(0.0, object.width_mil / 2.0));
    } else if (object.kind == "Pad") {
        include_bounds(
            object.x_mil, object.y_mil,
            std::max(object.width_mil, object.height_mil) / 2.0);
    }
    for (const auto& ring : object.pour_rings) {
        for (const auto& point : ring) {
            include_bounds(point.x_mil, point.y_mil, 0.0);
        }
    }
    for (const auto& path : object.stroke_paths) {
        for (const auto& point : path) {
            include_bounds(
                point.x_mil, point.y_mil,
                std::max(0.0, object.stroke_width_mil / 2.0));
        }
    }
    if (has_bounds) {
        evidence["boundsMil"] = {
            {"minX", min_x},
            {"minY", min_y},
            {"maxX", max_x},
            {"maxY", max_y},
        };
    }
    return evidence;
}

json clearance_pair_evidence(
    const eda_fixer::HighLowVoltageFinding& finding) {
    return {
        {"highVoltageObject",
         clearance_object_evidence(finding.high)},
        {"lowVoltageObject",
         clearance_object_evidence(finding.low)},
        {"copperEdgeGapMm",
         finding.measurement.edge_gap_mm},
        {"copperOverlap",
         finding.measurement.overlap},
        {"measurementQuality",
         finding.measurement.measurement_quality},
        {"geometryQualityA",
         finding.measurement.geometry_quality_a},
        {"geometryQualityB",
         finding.measurement.geometry_quality_b},
    };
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
        if (option == "--skip-drc") {
            args.skip_drc = true;
            continue;
        }
        if (option == "--pcb-index") {
            if (i + 1 >= argc) {
                return fail("Missing value for --pcb-index");
            }
            char* end = nullptr;
            const long value = std::strtol(argv[++i], &end, 10);
            if (end == argv[i] || *end != '\0' || value < 0 ||
                value > 10000) {
                return fail("Invalid --pcb-index value");
            }
            args.pcb_index = static_cast<int>(value);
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

    json device_semantics = json::object();
    const char* semantics_env = std::getenv("EDA_DEVICE_SEMANTICS");
    const std::string semantics_file =
        semantics_env == nullptr || *semantics_env == '\0'
            ? "device-semantics.json" : semantics_env;
    try {
        device_semantics =
            eda_fixer::load_device_semantics(semantics_file);
    } catch (const std::exception& error) {
        return fail(std::string("Device semantics failed: ") +
                    error.what());
    }

    json rules_config = json::object();
    const char* rules_file_env = std::getenv("EDA_RULES_FILE");
    const std::string rules_file =
        rules_file_env == nullptr || *rules_file_env == '\0'
            ? "rules.json" : rules_file_env;
    try {
        rules_config = eda_fixer::load_rules_config(rules_file);
    } catch (const std::exception& error) {
        return fail(std::string("Rules configuration failed: ") +
                    error.what());
    }
    eda_fixer::HighLowVoltageConfig safety_clearance_config;
    try {
        safety_clearance_config =
            eda_fixer::parse_high_low_voltage_config(rules_config);
    } catch (const std::exception& error) {
        return fail(std::string("Rules configuration failed: ") +
                    error.what());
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
        "; const initialSchematics = await eda.dmt_Schematic.getAllSchematicsInfo(); const initialSchematic = initialSchematics.find(s => s.name === identity.schematicName); const initialPage = initialSchematic && initialSchematic.page.find(p => p.name === identity.pageName); if (initialPage) { const initialTabId = await eda.dmt_EditorControl.openDocument(initialPage.uuid); if (initialTabId) await eda.dmt_EditorControl.waitForDocumentReady(initialTabId); } const regionResult = "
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
        "  const properties = detail.ok && detail.value && detail.value.properties ? detail.value.properties : {}; "
        "  const pins = await "
"eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId("
"element.primitiveId); "
"  globalThis.__edaComponentNameCache = "
"    globalThis.__edaComponentNameCache || {}; "
"  const componentCacheKey = identity.projectId; "
"  if (!globalThis.__edaComponentNameCache["
"      componentCacheKey]) { "
"  let componentResponse = null;\n"
"  try {\n"
"    if (typeof eda.sch_PrimitiveComponent.getAll === 'function') {\n"
"      componentResponse = await eda.sch_PrimitiveComponent.getAll();\n"
"    }\n"
"  } catch (error) {\n"
"    componentResponse = null;\n"
"  }\n"
"  const componentList = Array.isArray(componentResponse)\n"
"      ? componentResponse\n"
"      : (componentResponse && Array.isArray(componentResponse.value)\n"
"          ? componentResponse.value : []);\n"
"  const componentNameById = {};\n"
"  for (const componentElement of componentList) {\n"
"    let componentState = null;\n"
"    try {\n"
"      if (typeof componentElement.getState_Component === 'function') {\n"
"        componentState = componentElement.getState_Component();\n"
"      }\n"
"    } catch (error) {\n"
"      componentState = null;\n"
"    }\n"
"    const name =\n"
"        componentState && typeof componentState.name === 'string'\n"
"            ? componentState.name\n"
"            : componentElement && componentElement.component && \n"
"              typeof componentElement.component.name === 'string'\n"
"                ? componentElement.component.name : '';\n"
"    if (name) {\n"
"      componentNameById[componentElement.primitiveId] = name;\n"
"    }\n"
"  }\n"
"    globalThis.__edaComponentNameCache["
"      componentCacheKey] = componentNameById; "
"  } "
"  const componentNameById = "
"    globalThis.__edaComponentNameCache["
"      componentCacheKey]; "
"  let currentStateResponse = null;\n"
"  try {\n"
"    if (typeof eda.sch_PrimitiveComponent.getState_Component === 'function') {\n"
"      currentStateResponse = await eda.sch_PrimitiveComponent.getState_Component(element.primitiveId);\n"
"    }\n"
"  } catch (error) {\n"
"    currentStateResponse = null;\n"
"  }\n"
"  const currentState =\n"
"      currentStateResponse && currentStateResponse.value !== undefined\n"
"          ? currentStateResponse.value : currentStateResponse;\n"
"  const primitiveComponentName =\n"
"      componentNameById[element.primitiveId] ||\n"
"      (currentState && typeof currentState.name === 'string'\n"
"          ? currentState.name : '') || '';\n"
"  const componentName = detail.ok && detail.value && "
"detail.value.properties ? "
"(detail.value.properties.DeviceName || "
"detail.value.properties.Name || null) : null; "
"  components.push({"
        "    primitiveId: element.primitiveId, "
        "    designator: element.designator || "
        "      (detail.ok && detail.value ? detail.value.designator : null), "
        "    value, properties, "
"    componentName: primitiveComponentName || componentName,     availableComponents: componentNameById, "
"    pins: (pins || []).map(pin => ({ "
"      pinId: pin.getState_PrimitiveId(), "
"      pinNumber: pin.getState_PinNumber(), "
"      pinType: pin.getState_pinType ? "
"        pin.getState_pinType() : null, "
"      noConnected: pin.getState_NoConnected(), "
"      x: pin.getState_X(), "
"      y: pin.getState_Y() "
"    })), "
        "    detailOk: detail.ok, "
        "    error: detail.ok ? null : detail.error "
        "  }); "
        "} ";

    const std::string skip_drc_value =
        args.skip_drc ? "true" : "false";
    code +=
        "const skipDrc = " + skip_drc_value + "; "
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
        "const items = (!skipDrc && ready) ? "
        "await eda.sch_Drc.check(true, false, true) : []; "
        "const netlistText = ready ? "
        "await eda.sch_Netlist.getNetlist('JLCEDA') : ''; "
        "return { components, drc: {"
        "pageUuid: page.uuid, tabId, ready, consistent, items"
        "}, netlistText };";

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

        const std::string save_value =
            item.contains("value") && item["value"].is_string()
                ? item["value"].get<std::string>()
                : std::string{};
        const std::string component_name =
            item.contains("componentName") &&
                    item["componentName"].is_string()
                ? item["componentName"].get<std::string>()
                : std::string{};
        const json properties =
            item.contains("properties") &&
                    item["properties"].is_object()
                ? item["properties"]
                : json::object();

        components.push_back({
            {"primitiveId", primitive_id},
            {"designator", designator},
            {"value", save_value},
            {"properties", properties},
            {"componentName", component_name},
            {"availableComponents", item.value("availableComponents", json::object())},
            {"pins", item.value("pins", json::array())},
            {"detailOk", item.value("detailOk", false)},
        });

        if (!item.value("detailOk", false)) {
            issues.push_back(issue(
                "COMPONENT_DETAIL_UNAVAILABLE", "error",
                "Unable to read component details",
                {primitive_id}, designator));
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

        if (value.empty() &&
            !has_component_identity(component_name, properties)) {
            json missing_value = issue(
                "MISSING_VALUE", "warning",
                "Component has no Value or usable device identity",
                {primitive_id}, designator);
            missing_value["fingerprint"] =
                "rule=MISSING_VALUE|primitives=" + primitive_id;
            missing_value["source"] = "component";
            missing_value["evidence"] = {
                {"componentName", component_name},
                {"device", property_identity_text(properties, "Device")},
                {"manufacturerPart",
                 property_identity_text(properties, "Manufacturer Part")},
                {"valuePropertyPresent", properties.contains("Value")},
            };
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

    std::map<std::string, json> physical_pins;
    std::set<std::string> reserved_designators;
    json ignored_diagnostics = json::array();
    for (const json& component : components) {
        const std::string designator =
            component.value("designator", std::string{});
        const json properties =
            component.value("properties", json::object());
        if (!designator.empty() && reserved_component(properties)) {
            reserved_designators.insert(designator);
        }
    }
    std::set<std::string> power_flag_nets;
    for (const json& item : payload["components"]) {
        const std::string component_name =
            item.contains("componentName") &&
                    item["componentName"].is_string()
                ? item["componentName"].get<std::string>()
                : std::string{};
        if (component_name.rfind("Power-", 0) == 0) {
            power_flag_nets.insert(component_name.substr(6));
        }
        const std::string designator =
            item.contains("designator") &&
                    item["designator"].is_string()
                ? item["designator"].get<std::string>()
                : std::string{};
        if (item.contains("pins") && item["pins"].is_array()) {
            for (const json& pin : item["pins"]) {
                const std::string number =
                    semantic_string(pin, "pinNumber");
                if (!designator.empty() && !number.empty()) {
                    physical_pins[designator + "|" + number] = pin;
                }
            }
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

                const std::string native_net =
                    drc_item.value("net", std::string{});
                const bool ignore_native =
                    (code == "FLOATING_PIN" ||
                     code == "DANGLING_WIRE") &&
                    (intent_test_net(native_net) ||
                     reserved_designators.find(designator) !=
                         reserved_designators.end());
                if (ignore_native) {
                    ignored_diagnostics.push_back({
                        {"code", code},
                        {"reason",
                         intent_test_net(native_net)
                             ? "intentional_test_net"
                             : "reserved_component"},
                        {"designator", designator},
                        {"net", native_net},
                    });
                    continue;
                }

                json native_issue = issue(
                    code, severity,
                    "Native DRC reported rule " + rule,
                    primitive_ids, designator);
                native_issue["source"] = "native-drc";
                native_issue["rule"] = rule;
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
    std::set<std::string> project_designators;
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
            std::map<std::string, std::vector<json>>
                semantic_net_pins;
            json net_members = json::object();
            std::vector<json> semantic_unconnected_pins;
            std::size_t semantic_output_pin_count = 0;
            std::map<std::string, std::set<std::string>>
                nets_by_component;
            std::map<std::string, std::string>
                value_by_designator;
            std::map<std::string, std::string>
                name_by_designator;
            for (const json& component : components) {
                if (!component.is_object()) {
                    continue;
                }
                const std::string designator =
                    component.value("designator", std::string{});
                if (designator.empty()) {
                    continue;
                }
                const std::string component_name =
                    component.value("componentName", std::string{});
                const std::string explicit_value =
                    component.value("value", std::string{});
                name_by_designator[designator] = component_name;
                value_by_designator[designator] =
                    explicit_value.empty()
                        ? component_name : explicit_value;
            }

            for (auto component_it = components_map.begin();
                 component_it != components_map.end(); ++component_it) {
                const std::string unique_id = component_it.key();
                const json& component = component_it.value();
                const json props =
                    component.value("props", json::object());
                const std::string designator =
                    props.value("Designator", std::string{});
                if (!designator.empty()) {
                    project_designators.insert(designator);
                }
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

                    const std::string semantic_number =
                        semantic_string(pin, "number", pin_it.key());
                    std::string semantic_type =
                        semantic_pin_type(pin);
                    bool semantic_nc =
                        semantic_flag(pin, "noConnected") ||
                        semantic_flag(pin, "nc");
                    bool semantic_has_position = false;
                    double semantic_x = 0.0;
                    double semantic_y = 0.0;
                    std::string semantic_pin_id;
                    const auto physical_it = physical_pins.find(
                        designator + "|" + semantic_number);
                    if (physical_it != physical_pins.end()) {
                        const json& physical = physical_it->second;
                        semantic_type = semantic_pin_type(physical);
                        semantic_nc =
                            semantic_flag(physical, "noConnected");
                        semantic_x = semantic_coordinate(physical, "x");
                        semantic_y = semantic_coordinate(physical, "y");
                        semantic_pin_id =
                            semantic_string(physical, "pinId");
                        semantic_has_position = true;
                    }
                    const std::string semantic_pin_name =
                        semantic_string(pin, "name");
                    const std::string configured_type =
                        eda_fixer::lookup_device_pin_type(
                            device_semantics, device_name,
                            semantic_number, semantic_pin_name);
                    const std::string known_type =
                        configured_type.empty()
                            ? known_component_pin_type(
                                  device_name, semantic_number)
                            : configured_type;
                    if (!known_type.empty()) {
                        semantic_type = known_type;
                    }
                    if (semantic_output(semantic_type)) {
                        ++semantic_output_pin_count;
                    }
                    json semantic_pin = {
                        {"component", designator},
                        {"componentName", device_name},
                        {"pinNumber", semantic_number},
                        {"pinId", semantic_pin_id},
                        {"pinType", semantic_type},
                        {"noConnected", semantic_nc},
                        {"net", net},
                        {"x", semantic_x},
                        {"y", semantic_y},
                        {"hasPosition", semantic_has_position},
                    };
                    if (!net.empty()) {
                        semantic_net_pins[net].push_back(
                            std::move(semantic_pin));
                    } else {
                        semantic_unconnected_pins.push_back(
                            std::move(semantic_pin));
                    }
                    if (!net.empty()) {
                        all_nets.insert(net);
                        if (is_ground_net(net)) {
                            ground_nets.insert(net);
                        } else if (is_power_net(net)) {
                            power_nets.insert(net);
                        }
                    }
                }

                if (!designator.empty()) {
                    for (const std::string& net : pin_nets) {
                        if (!net.empty()) {
                            nets_by_component[designator].insert(net);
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
                    const double component_capacitance_uf =
                    parse_capacitance_uf(value_by_designator[designator]);
                if (has_power && has_ground &&
                    component_capacitance_uf >= 0.01 &&
                    component_capacitance_uf <= 10.0) {
                        for (const std::string& net : component_nets) {
                            if (is_power_net(net)) {
                                decoupled_power_nets.insert(net);
                            }
                        }
                    }
                }
            }


            double decoupling_radius_mm = 5.0;
            if (const char* raw_radius =
                    std::getenv("EDA_DECOUPLING_RADIUS_MM")) {
                char* radius_end = nullptr;
                const double parsed_radius =
                    std::strtod(raw_radius, &radius_end);
                if (radius_end != raw_radius &&
                    parsed_radius >= 5.0 && parsed_radius <= 10.0) {
                    decoupling_radius_mm = parsed_radius;
                }
            }
            constexpr double schematic_mm_per_unit = 0.254;

            struct DecouplingCapInfo {
                std::string designator;
                std::string value;
                double capacitance_uf = 0.0;
                std::map<std::string, std::vector<json>> power_points;
            };
            std::vector<DecouplingCapInfo> valid_decoupling_caps;

            for (const auto& component_nets : nets_by_component) {
                const std::string& designator = component_nets.first;
                if (!is_capacitor(
                        designator,
                        name_by_designator[designator])) {
                    continue;
                }

                bool has_power = false;
                bool has_ground = false;
                for (const std::string& net : component_nets.second) {
                    has_power = has_power || is_power_net(net);
                    has_ground = has_ground || is_ground_net(net);
                }
                if (!has_power || !has_ground) {
                    continue;
                }

                const double capacitance_uf =
                    parse_capacitance_uf(value_by_designator[designator]);
                if (capacitance_uf < 0.01 || capacitance_uf > 10.0) {
                    continue;
                }

                DecouplingCapInfo cap;
                cap.designator = designator;
                cap.value = value_by_designator[designator];
                cap.capacitance_uf = capacitance_uf;

                for (const std::string& net : component_nets.second) {
                    if (!is_power_net(net)) {
                        continue;
                    }
                    const auto pins_it = semantic_net_pins.find(net);
                    if (pins_it == semantic_net_pins.end()) {
                        continue;
                    }
                    for (const json& pin : pins_it->second) {
                        if (semantic_string(pin, "component") !=
                            designator) {
                            continue;
                        }
                        if (pin.value("hasPosition", false)) {
                            cap.power_points[net].push_back(pin);
                        }
                    }
                }
                if (!cap.power_points.empty()) {
                    valid_decoupling_caps.push_back(std::move(cap));
                }
            }

            json pull_networks = json::object();
            std::map<std::string, std::vector<json>>
                pull_observations;

            for (const auto& component_nets : nets_by_component) {
                const std::string& designator = component_nets.first;
                if (!is_resistor(
                        designator,
                        name_by_designator[designator])) {
                    continue;
                }

                std::vector<std::string> signal_nets;
                bool has_power = false;
                bool has_ground = false;
                for (const std::string& net : component_nets.second) {
                    if (is_power_net(net)) {
                        has_power = true;
                    } else if (is_ground_net(net)) {
                        has_ground = true;
                    } else {
                        signal_nets.push_back(net);
                    }
                }

                if (signal_nets.size() != 1 ||
                    has_power == has_ground) {
                    continue;
                }

                const std::string& signal_net = signal_nets.front();
                json observation = {
                    {"designator", designator},
                    {"value", value_by_designator[designator]},
                    {"direction", has_power ? "pull-up" : "pull-down"},
                    {"supplyNet", has_power ? "power" : "ground"},
                };
                pull_networks[signal_net].push_back(observation);
                pull_observations[signal_net].push_back(
                    std::move(observation));
            }

            for (const auto& entry : pull_observations) {
                bool has_pull_up = false;
                bool has_pull_down = false;
                std::vector<std::string> designators;
                for (const json& observation : entry.second) {
                    const std::string direction =
                        observation.value(
                            "direction", std::string{});
                    has_pull_up =
                        has_pull_up || direction == "pull-up";
                    has_pull_down =
                        has_pull_down || direction == "pull-down";
                    designators.push_back(
                        observation.value(
                            "designator", std::string{}));
                }
                if (!has_pull_up || !has_pull_down) {
                    continue;
                }

                json finding = issue(
                    "PULL_DIRECTION_CONFLICT", "suggestion",
                    "Signal net " + entry.first +
                        " has both pull-up and pull-down resistors",
                    {});
                finding["source"] = "schematic";
                finding["net"] = entry.first;
                finding["fingerprint"] =
                    semantic_fingerprint(
                        "PULL_DIRECTION_CONFLICT",
                        entry.first, designators);
                finding["evidence"] = {
                    {"net", entry.first},
                    {"pullNetworks", entry.second},
                };
                finding["recommendation"] =
                    "Confirm whether the resistor network is an intended "
                    "divider or a conflicting configuration";
                issues.push_back(std::move(finding));
                ++design_diagnostic_count;
            }

            for (const auto& net_entry : semantic_net_pins) {
                json pins = json::array();
                for (const json& pin : net_entry.second) {
                    pins.push_back({
                        {"designator",
                         semantic_string(pin, "component")},
                        {"componentName",
                         semantic_string(pin, "componentName")},
                        {"pinNumber",
                         semantic_string(pin, "pinNumber")},
                        {"pinType",
                         semantic_string(pin, "pinType")},
                    });
                }
                net_members[net_entry.first] = std::move(pins);
            }

            std::set<std::string> available_component_names;
            for (const json& component : components) {
                if (!component.contains("availableComponents") ||
                    !component["availableComponents"].is_object()) {
                    continue;
                }
                for (auto it =
                         component["availableComponents"].begin();
                     it != component["availableComponents"].end(); ++it) {
                    if (it.value().is_string()) {
                        available_component_names.insert(
                            it.value().get<std::string>());
                    }
                }
            }

            const auto has_named_power_flag =
                [&](const std::string& net) {
                    std::string normalized_net = net;
                    std::transform(
                        normalized_net.begin(), normalized_net.end(),
                        normalized_net.begin(),
                        [](unsigned char ch) {
                            return static_cast<char>(std::tolower(ch));
                        });
                    for (const std::string& raw_name :
                         available_component_names) {
                        std::string name = raw_name;
                        std::transform(
                            name.begin(), name.end(), name.begin(),
                            [](unsigned char ch) {
                                return static_cast<char>(
                                    std::tolower(ch));
                            });
                        if (name == "power-" + normalized_net ||
                            name == "pwr-" + normalized_net) {
                            return true;
                        }
                    }
                    return false;
                };

            for (const auto& semantic_entry : semantic_net_pins) {
                const std::string& semantic_net = semantic_entry.first;
                if (intent_test_net(semantic_net)) {
                    ignored_diagnostics.push_back({
                        {"code", "SEMANTIC_TEST_NET"},
                        {"reason", "intentional_test_net"},
                        {"net", semantic_net},
                    });
                    continue;
                }
                std::vector<std::string> output_pins;
                std::vector<std::string> unknown_pins;
                bool has_source =
                    power_flag_nets.find(semantic_net) !=
                    power_flag_nets.end();
                for (const json& pin : semantic_entry.second) {
                    const std::string type =
                        semantic_string(pin, "pinType");
                    const std::string label =
                        semantic_string(pin, "component") + "." +
                        semantic_string(pin, "pinNumber");
                    if (semantic_output(type)) {
                        output_pins.push_back(label);
                    } else if (type.empty() || type == "undefined") {
                        unknown_pins.push_back(label);
                    }
                    const std::string source_component =
                        semantic_string(pin, "componentName");
                    if (eda_fixer::lookup_device_power_source(
                            device_semantics, source_component) ||
                        semantic_component_power_source(
                            source_component)) {
                        has_source = true;
                    }
                    has_source =
                        has_source ||
                        semantic_power_source(type, source_component);
                }
                if (output_pins.size() >= 2) {
                    json finding = issue(
                        "MULTIPLE_OUTPUT_DRIVERS", "error",
                        "Multiple Output pins are connected to net " +
                            semantic_net, {});
                    finding["source"] = "netlist";
                    finding["fingerprint"] =
                        semantic_fingerprint(
                            "MULTIPLE_OUTPUT_DRIVERS", semantic_net,
                            output_pins);
                    finding["evidence"] = {
                        {"net", semantic_net},
                        {"outputPins", output_pins},
                        {"unknownPinTypes", unknown_pins},
                    };
                    issues.push_back(std::move(finding));
                    ++design_diagnostic_count;
                }
                if (is_power_net(semantic_net) && !has_source && !has_named_power_flag(semantic_net)) {
                    json finding = issue(
                        "POWER_NET_UNSOURCED", "warning",
                        "Power net " + semantic_net +
                            " has no identified Power Output or Power Flag",
                        {});
                    finding["source"] = "netlist";
                    finding["fingerprint"] =
                        semantic_fingerprint(
                            "POWER_NET_UNSOURCED", semantic_net, {});
                    finding["evidence"] = {
                        {"net", semantic_net},
                        {"unknownPinTypes", unknown_pins},
                        {"powerFlagFound",
                         power_flag_nets.find(semantic_net) !=
                             power_flag_nets.end()},
                    };
                    issues.push_back(std::move(finding));
                    ++design_diagnostic_count;
                }
            }

            for (const json& pin : semantic_unconnected_pins) {
                const std::string pin_component =
                    semantic_string(pin, "component");
                if (pin.value("noConnected", false) ||
                    reserved_designators.find(pin_component) !=
                        reserved_designators.end()) {
                    if (reserved_designators.find(pin_component) !=
                        reserved_designators.end()) {
                        ignored_diagnostics.push_back({
                            {"code", "PIN_NO_NET_NO_NC"},
                            {"reason", "reserved_component"},
                            {"designator", pin_component},
                        });
                    }
                    continue;
                }
                const std::string label =
                    semantic_string(pin, "component") + "." +
                    semantic_string(pin, "pinNumber");
                std::vector<std::string> pin_ids;
                const std::string pin_id =
                    semantic_string(pin, "pinId");
                if (!pin_id.empty()) {
                    pin_ids.push_back(pin_id);
                }
                json finding = issue(
                    "PIN_NO_NET_NO_NC", "suggestion",
                    "Pin " + label + " has no net and no NC marker",
                    pin_ids, pin_component);
                finding["source"] = "schematic";
                finding["fingerprint"] =
                    semantic_fingerprint(
                        "PIN_NO_NET_NO_NC", "", {label});
                finding["evidence"] = pin;
                issues.push_back(std::move(finding));
                ++design_diagnostic_count;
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
                annotate_missing_decoupling_intent(missing);
                missing["confidence"] = "medium";
                missing["recommendation"] =
                    "Review whether a 100nF local decoupling capacitor is "
                    "required; do not add it automatically";
                issues.push_back(std::move(missing));
                ++design_diagnostic_count;
            }

            for (const auto& net_entry : semantic_net_pins) {
                const std::string& power_net = net_entry.first;
                if (!is_power_net(power_net)) {
                    continue;
                }

                std::vector<const DecouplingCapInfo*> net_caps;
                for (const DecouplingCapInfo& cap :
                     valid_decoupling_caps) {
                    if (cap.power_points.find(power_net) !=
                        cap.power_points.end()) {
                        net_caps.push_back(&cap);
                    }
                }
                if (net_caps.empty()) {
                    continue;
                }

                for (const json& pin : net_entry.second) {
                    if (semantic_string(pin, "pinType") != "power" ||
                        !pin.value("hasPosition", false)) {
                        continue;
                    }
                    const std::string designator =
                        semantic_string(pin, "component");
                    if (is_capacitor(
                            designator,
                            name_by_designator[designator])) {
                        continue;
                    }

                    const double pin_x =
                        semantic_coordinate(pin, "x");
                    const double pin_y =
                        semantic_coordinate(pin, "y");
                    bool found_cap = false;
                    double nearest_mm = 0.0;
                    const DecouplingCapInfo* nearest_cap = nullptr;
                    std::string nearest_cap_pin;

                    for (const DecouplingCapInfo* cap : net_caps) {
                        const auto points_it =
                            cap->power_points.find(power_net);
                        if (points_it == cap->power_points.end()) {
                            continue;
                        }
                        for (const json& cap_pin : points_it->second) {
                            const double dx =
                                pin_x -
                                semantic_coordinate(cap_pin, "x");
                            const double dy =
                                pin_y -
                                semantic_coordinate(cap_pin, "y");
                            const double distance_mm =
                                std::sqrt(dx * dx + dy * dy) *
                                schematic_mm_per_unit;
                            if (!found_cap ||
                                distance_mm < nearest_mm) {
                                found_cap = true;
                                nearest_mm = distance_mm;
                                nearest_cap = cap;
                                nearest_cap_pin =
                                    semantic_string(
                                        cap_pin, "pinNumber");
                            }
                        }
                    }

                    if (!found_cap ||
                        nearest_mm <= decoupling_radius_mm ||
                        nearest_cap == nullptr) {
                        continue;
                    }

                    const std::string pin_label =
                        designator + "." +
                        semantic_string(pin, "pinNumber");
                    json finding = issue(
                        "MISSING_NEARBY_DECOUPLING", "warning",
                        "Nearest valid decoupling capacitor on " +
                            power_net + " is outside the " +
                            std::to_string(decoupling_radius_mm) +
                            "mm radius", {});
                    finding["source"] = "schematic";
                    finding["powerNet"] = power_net;
                    finding["designator"] = designator;
                    finding["fingerprint"] =
                        semantic_fingerprint(
                            "MISSING_NEARBY_DECOUPLING",
                            power_net, {pin_label});
                    finding["evidence"] = {
                        {"powerNet", power_net},
                        {"powerPin", pin_label},
                        {"nearestCapacitor",
                         nearest_cap->designator},
                        {"nearestCapacitorPin",
                         nearest_cap_pin},
                        {"nearestCapacitorValue",
                         nearest_cap->value},
                        {"nearestCapacitanceUf",
                         nearest_cap->capacitance_uf},
                        {"distanceMm", nearest_mm},
                        {"radiusMm", decoupling_radius_mm},
                        {"coordinateUnit", "10mil"},
                    };
                    annotate_decoupling_placement_intent(
                        finding, finding["evidence"]);
                    finding["confidence"] = "medium";
                    finding["recommendation"] =
                        "Review local decoupling placement; do not move "
                        "or add components automatically";
                    issues.push_back(std::move(finding));
                    ++design_diagnostic_count;
                }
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
                {"semanticOutputPinCount",
                 semantic_output_pin_count},
                {"decouplingRadiusMm", decoupling_radius_mm},
                {"validDecouplingCapacitors",
                 valid_decoupling_caps.size()},
                {"pullNetworks", pull_networks},
                {"diagnostics", design_diagnostic_count},
                {"ignoredByDesignIntent", ignored_diagnostics},
                {"netMembers", net_members},
            };
        } catch (const std::exception& error) {
            issues.push_back(issue(
                "NETLIST_DIAGNOSTIC_FAILED", "warning",
                std::string("Unable to parse netlist diagnostics: ") +
                    error.what(),
                {}));
        }
    }

    double via_clearance_mm = 0.2;
    if (const char* raw_clearance =
            std::getenv("EDA_VIA_CLEARANCE_MM")) {
        char* clearance_end = nullptr;
        const double parsed_clearance =
            std::strtod(raw_clearance, &clearance_end);
        if (clearance_end != raw_clearance &&
            parsed_clearance >= 0.05 &&
            parsed_clearance <= 1.0) {
            via_clearance_mm = parsed_clearance;
        }
    }

    double diff_pair_skew_mil = 5.0;
    if (const char* raw_skew =
            std::getenv("EDA_DIFF_PAIR_SKEW_MIL")) {
        char* skew_end = nullptr;
        const double parsed_skew =
            std::strtod(raw_skew, &skew_end);
        if (skew_end != raw_skew && parsed_skew >= 0.1 &&
            parsed_skew <= 100.0) {
            diff_pair_skew_mil = parsed_skew;
        }
    }
    double pcb_decoupling_radius_mm = 5.0;
    if (const char* raw_radius =
            std::getenv("EDA_DECOUPLING_RADIUS_MM")) {
        char* radius_end = nullptr;
        const double parsed_radius =
            std::strtod(raw_radius, &radius_end);
        if (radius_end != raw_radius &&
            parsed_radius >= 5.0 && parsed_radius <= 10.0) {
            pcb_decoupling_radius_mm = parsed_radius;
        }
    }

    json schematic_designators = json::array();
    if (!project_designators.empty()) {
        for (const std::string& designator : project_designators) {
            schematic_designators.push_back(designator);
        }
    } else {
        for (const json& component : components) {
            const std::string designator =
                component.value("designator", std::string{});
            if (!designator.empty()) {
                schematic_designators.push_back(designator);
            }
        }
    }

    json schematic_values = json::object();
    for (const json& component : components) {
        if (!component.is_object()) {
            continue;
        }
        const std::string designator =
            component.value("designator", std::string{});
        if (designator.empty()) {
            continue;
        }
        std::string value =
            component.value("value", std::string{});
        if (value.empty()) {
            value =
                component.value("componentName", std::string{});
        }
        if (!value.empty()) {
            schematic_values[designator] = value;
        }
    }

    const json pcb_identity = {
        {"schematicName", args.schematic},
        {"pageName", args.page},
        {"viaClearanceMm", via_clearance_mm},
        {"planeClearanceMm", via_clearance_mm},
        {"boardEdgeClearanceMm", via_clearance_mm},
        {"decouplingRadiusMm", pcb_decoupling_radius_mm},
        {"diffPairSkewMil", diff_pair_skew_mil},
        {"schematicDesignators", schematic_designators},
        {"schematicValues", schematic_values},
        {"pcbIndex", args.pcb_index},
        {"highLowVoltage",
         {
             {"enabled", safety_clearance_config.enabled},
             {"clearanceMm", safety_clearance_config.clearance_mm},
             {"highVoltageNetPatterns",
              safety_clearance_config.high_voltage_net_patterns},
             {"lowVoltageNetPatterns",
              safety_clearance_config.low_voltage_net_patterns},
             {"excludedDesignatorPatterns",
              safety_clearance_config.excluded_designator_patterns},
             {"excludedComponentPatterns",
              safety_clearance_config.excluded_component_patterns},
         }},
    };
    const std::string pcb_code =
        "const identity = " + pcb_identity.dump() + "; "
        "const pcbResult = await eda.dmt_Pcb.getAllPcbsInfo(); "
        "const pcbs = Array.isArray(pcbResult) "
        "  ? pcbResult "
        "  : (pcbResult && Array.isArray(pcbResult.value) "
        "      ? pcbResult.value : []); "
        "const pcbCandidates = pcbs.filter("
        "  p => p.parentBoardName); "
        "const pcbTotal = pcbCandidates.length; "
        "const pcb = pcbCandidates[identity.pcbIndex] || null; "
        "let ready = false; "
        "let vias = []; "
        "const planeMap = {}; "
        "let pourCount = 0; "
        "let pouredCount = 0; "
        "let unmappedPouredCount = 0; "
        "let pouredGridFillCount = 0; "
        "let primitiveFillCount = 0; "
        "let primitiveFillUnsupportedCount = 0; "
        "let planeGeometrySkipped = 0; "
        "const edgeMap = {}; "
        "let boardOutlineCount = 0; "
        "let trackCount = 0; "
        "let arcCount = 0; "
        "let padCount = 0; "
        "let unsupportedPadCount = 0; "
        "const dfmMap = {}; "
        "let viaInPadCount = 0; "
        "let thinTraceCount = 0; "
        "let powerTraceTooNarrowCount = 0; "
        "let pcbDecouplingTooFarCount = 0; "
        "const netTrackLengthMil = {}; "
        "let diffPairDiagnostics = 0; "
        "let blindViaCount = 0; "
        "const pcbOrphanComponents = []; "
        "let pouredEdgeCheckSkipped = 0; "
        "const edgeCopperSurfaces = []; "
        "const highLowVoltageConfig = identity.highLowVoltage || {}; "
        "const highLowVoltageCandidates = []; "
        "let highLowVoltageUnsupportedObjects = 0; "
        "const highLowVoltageWildcard = (pattern, value) => { "
        "  let patternIndex = 0; let valueIndex = 0; "
        "  let starIndex = -1; let starValueIndex = 0; "
        "  while (valueIndex < value.length) { "
        "    if (patternIndex < pattern.length && "
        "        (pattern[patternIndex] === '?' || "
        "         pattern[patternIndex] === value[valueIndex])) { "
        "      patternIndex += 1; valueIndex += 1; "
        "    } else if (patternIndex < pattern.length && "
        "               pattern[patternIndex] === '*') { "
        "      starIndex = patternIndex; patternIndex += 1; "
        "      starValueIndex = valueIndex; "
        "    } else if (starIndex >= 0) { "
        "      patternIndex = starIndex + 1; "
        "      starValueIndex += 1; valueIndex = starValueIndex; "
        "    } else { return false; } "
        "  } "
        "  while (patternIndex < pattern.length && "
        "         pattern[patternIndex] === '*') patternIndex += 1; "
        "  return patternIndex === pattern.length; "
        "}; "
        "const highLowVoltageHighPatterns = "
        "  (highLowVoltageConfig.highVoltageNetPatterns || [])"
        "    .map(value => String(value).toUpperCase()); "
        "const highLowVoltageLowPatterns = "
        "  (highLowVoltageConfig.lowVoltageNetPatterns || [])"
        "    .map(value => String(value).toUpperCase()); "
        "const highLowVoltageDomainCache = {}; "
        "const highLowVoltageDomain = rawNet => { "
        "  const net = String(rawNet || ''); "
        "  if (!net || !highLowVoltageConfig.enabled) return ''; "
        "  if (Object.prototype.hasOwnProperty.call("
        "      highLowVoltageDomainCache, net)) { "
        "    return highLowVoltageDomainCache[net]; "
        "  } "
        "  const upper = net.toUpperCase(); "
        "  let domain = ''; "
        "  if (highLowVoltageHighPatterns.some(pattern => "
        "      highLowVoltageWildcard(pattern, upper))) { "
        "    domain = 'high'; "
        "  } else if (highLowVoltageLowPatterns.some(pattern => "
        "      highLowVoltageWildcard(pattern, upper))) { "
        "    domain = 'low'; "
        "  } "
        "  highLowVoltageDomainCache[net] = domain; "
        "  return domain; "
        "}; "
        "const highLowVoltageAppendPoint = (ring, point) => { "
        "  if (!Number.isFinite(point.x) || "
        "      !Number.isFinite(point.y)) return; "
        "  const last = ring[ring.length - 1]; "
        "  if (last && Math.hypot("
        "      last.x - point.x, last.y - point.y) <= 1e-9) return; "
        "  ring.push({ "
        "    x: Number(point.x.toFixed(4)), "
        "    y: Number(point.y.toFixed(4)) "
        "  }); "
        "}; "
        "const highLowVoltageFromSource = (x, y) => ({ "
        "  x: Number(x) * 10, y: Number(y) * 10 "
        "}); "
        "const highLowVoltageSampleArc = ("
        "    ring, start, end, angleDeg, step) => { "
        "  const theta = Number(angleDeg) * Math.PI / 180; "
        "  const dx = end.x - start.x; "
        "  const dy = end.y - start.y; "
        "  const chord = Math.hypot(dx, dy); "
        "  if (!Number.isFinite(theta) || "
        "      Math.abs(theta) <= 1e-9 || "
        "      Math.abs(theta) >= 2 * Math.PI - 1e-9 || "
        "      chord <= 1e-9) { "
        "    highLowVoltageAppendPoint(ring, end); "
        "    return; "
        "  } "
        "  const half = Math.abs(theta) / 2; "
        "  const radius = chord / (2 * Math.sin(half)); "
        "  const h = radius * Math.cos(half) * "
        "    (theta > 0 ? 1 : -1); "
        "  const cx = (start.x + end.x) / 2 - "
        "    dy / chord * h; "
        "  const cy = (start.y + end.y) / 2 + "
        "    dx / chord * h; "
        "  const startAngle = Math.atan2("
        "    start.y - cy, start.x - cx); "
        "  const maxStep = Math.min("
        "    2 * Math.PI / 180, "
        "    2 * Math.acos(Math.max(-1, Math.min(1, "
        "      1 - 0.25 / radius)))); "
        "  const segments = Math.max(1, Math.min("
        "    720, Math.ceil(Math.abs(theta) / "
        "      Math.max(maxStep, 1e-6)))); "
        "  for (let i = 1; i <= segments; i += 1) { "
        "    if (i === segments) { "
        "      highLowVoltageAppendPoint(ring, end); "
        "      continue; "
        "    } "
        "    const angle = startAngle + theta * i / segments; "
        "    highLowVoltageAppendPoint(ring, { "
        "      x: cx + radius * Math.cos(angle), "
        "      y: cy + radius * Math.sin(angle) "
        "    }); "
        "  } "
        "}; "
        "const highLowVoltageSampleCubic = ("
        "    ring, p0, p1, p2, p3, step) => { "
        "  const estimate = Math.hypot("
        "      p1.x - p0.x, p1.y - p0.y) + "
        "    Math.hypot(p2.x - p1.x, p2.y - p1.y) + "
        "    Math.hypot(p3.x - p2.x, p3.y - p2.y); "
        "  const segments = Math.max(4, Math.min("
        "    128, Math.ceil(estimate / Math.max(step, 0.5)))); "
        "  for (let i = 1; i <= segments; i += 1) { "
        "    const t = i / segments; "
        "    const mt = 1 - t; "
        "    highLowVoltageAppendPoint(ring, { "
        "      x: mt * mt * mt * p0.x + "
        "        3 * mt * mt * t * p1.x + "
        "        3 * mt * t * t * p2.x + "
        "        t * t * t * p3.x, "
        "      y: mt * mt * mt * p0.y + "
        "        3 * mt * mt * t * p1.y + "
        "        3 * mt * t * t * p2.y + "
        "        t * t * t * p3.y "
        "    }); "
        "  } "
        "}; "
        "const highLowVoltageSampleSource = (source, step) => { "
        "  const ring = []; "
        "  if (!Array.isArray(source) || source.length < 2) return ring; "
        "  const head = typeof source[0] === 'string' "
        "    ? source[0].toUpperCase() : ''; "
        "  if (head === 'R') { "
        "    const x = Number(source[1]); "
        "    const y = Number(source[2]); "
        "    const width = Number(source[3]); "
        "    const height = Number(source[4]); "
        "    const rotation = Number(source[5] || 0); "
        "    if (![x, y, width, height].every(Number.isFinite) || "
        "        !Number.isFinite(rotation) || "
        "        Math.abs(rotation) > 1e-9 || "
        "        width <= 0 || height <= 0) return ring; "
        "    highLowVoltageAppendPoint(ring, highLowVoltageFromSource(x, y)); "
        "    highLowVoltageAppendPoint(ring, highLowVoltageFromSource(x + width, y)); "
        "    highLowVoltageAppendPoint(ring, highLowVoltageFromSource(x + width, y - height)); "
        "    highLowVoltageAppendPoint(ring, highLowVoltageFromSource(x, y - height)); "
        "    return ring; "
        "  } "
        "  if (head === 'CIRCLE') { "
        "    const cx = Number(source[1]); "
        "    const cy = Number(source[2]); "
        "    const radius = Number(source[3]); "
        "    if (![cx, cy, radius].every(Number.isFinite) || "
        "        radius <= 0) return ring; "
        "    for (let i = 0; i < 32; i += 1) { "
        "      const angle = 2 * Math.PI * i / 32; "
        "      highLowVoltageAppendPoint(ring, highLowVoltageFromSource("
        "        cx + radius * Math.cos(angle), "
        "        cy + radius * Math.sin(angle))); "
        "    } "
        "    return ring; "
        "  } "
        "  const isNumber = index => "
        "    typeof source[index] === 'number' && "
        "    Number.isFinite(source[index]); "
        "  if (!isNumber(0) || !isNumber(1)) return ring; "
        "  let current = highLowVoltageFromSource(source[0], source[1]); "
        "  highLowVoltageAppendPoint(ring, current); "
        "  let index = 2; "
        "  while (index < source.length) { "
        "    if (typeof source[index] === 'number') { "
        "      if (!isNumber(index) || !isNumber(index + 1)) break; "
        "      current = highLowVoltageFromSource("
        "        source[index], source[index + 1]); "
        "      highLowVoltageAppendPoint(ring, current); "
        "      index += 2; "
        "      continue; "
        "    } "
        "    const command = String(source[index]).toUpperCase(); "
        "    index += 1; "
        "    if (command === 'L') { "
        "      while (index + 1 < source.length && "
        "             isNumber(index) && isNumber(index + 1)) { "
        "        current = highLowVoltageFromSource("
        "          source[index], source[index + 1]); "
        "        highLowVoltageAppendPoint(ring, current); "
        "        index += 2; "
        "      } "
        "    } else if (command === 'ARC' || command === 'CARC') { "
        "      if (!isNumber(index) || !isNumber(index + 1) || "
        "          !isNumber(index + 2)) break; "
        "      const end = highLowVoltageFromSource("
        "        source[index + 1], source[index + 2]); "
        "      highLowVoltageSampleArc("
        "        ring, current, end, source[index], step); "
        "      current = end; "
        "      index += 3; "
        "    } else if (command === 'C') { "
        "      while (index + 5 < source.length && "
        "             isNumber(index) && isNumber(index + 1) && "
        "             isNumber(index + 2) && isNumber(index + 3) && "
        "             isNumber(index + 4) && isNumber(index + 5)) { "
        "        const p1 = highLowVoltageFromSource("
        "          source[index], source[index + 1]); "
        "        const p2 = highLowVoltageFromSource("
        "          source[index + 2], source[index + 3]); "
        "        const p3 = highLowVoltageFromSource("
        "          source[index + 4], source[index + 5]); "
        "        highLowVoltageSampleCubic("
        "          ring, current, p1, p2, p3, step); "
        "        current = p3; "
        "        index += 6; "
        "      } "
        "    } else { "
        "      break; "
        "    } "
        "  } "
        "  return ring; "
        "}; "
        "const highLowVoltagePathSources = path => { "
        "  if (!path) return []; "
        "  let rawSources = []; "
        "  try { "
        "    if (typeof path.getSourceStrictComplex === 'function') { "
        "      rawSources = path.getSourceStrictComplex(); "
        "    } else if (typeof path.getSource === 'function') { "
        "      const source = path.getSource(); "
        "      rawSources = Array.isArray(source) && "
        "        Array.isArray(source[0]) "
        "        ? source : [source]; "
        "    } "
        "  } catch (error) { "
        "    return []; "
        "  } "
        "  if (!Array.isArray(rawSources)) return []; "
        "  if (rawSources.length && "
        "      !Array.isArray(rawSources[0])) { "
        "    rawSources = [rawSources]; "
        "  } "
        "  return rawSources; "
        "}; "
        "const highLowVoltageDensify = (points, step) => { "
        "  const dense = []; "
        "  if (!Array.isArray(points) || !points.length) "
        "    return dense; "
        "  highLowVoltageAppendPoint(dense, points[0]); "
        "  for (let index = 1; index < points.length; index += 1) { "
        "    const start = points[index - 1]; "
        "    const end = points[index]; "
        "    const span = Math.hypot("
        "      end.x - start.x, end.y - start.y); "
        "    const pieces = Math.max(1, Math.ceil("
        "      span / Math.max(step, 0.5))); "
        "    for (let piece = 1; piece <= pieces; piece += 1) { "
        "      const ratio = piece / pieces; "
        "      highLowVoltageAppendPoint(dense, { "
        "        x: start.x + (end.x - start.x) * ratio, "
        "        y: start.y + (end.y - start.y) * ratio "
        "      }); "
        "    } "
        "  } "
        "  return dense; "
        "}; "
        "if (pcb && pcb.uuid) { "
        "  const tabId = await "
        "    eda.dmt_EditorControl.openDocument(pcb.uuid); "
        "  ready = tabId ? await "
        "    eda.dmt_EditorControl.waitForDocumentReady(tabId) "
        "    : false; "
        "  if (ready) { "
        "    const result = await eda.pcb_PrimitiveVia.getAll(); "
        "    const list = Array.isArray(result) "
        "      ? result "
        "      : (result && Array.isArray(result.value) "
        "          ? result.value : []); "
        "    vias = list.map(v => ({ "
        "      primitiveId: v.getState_PrimitiveId(), "
        "      net: v.getState_Net(), "
        "      x: v.getState_X(), "
        "      y: v.getState_Y(), "
        "      diameterMil: v.getState_Diameter(), "
        "      blindViaName: v.getState_DesignRuleBlindViaName(), "
        "      viaType: v.getState_ViaType() "
        "    })); "
        "    if (highLowVoltageConfig.enabled) { "
        "      for (const via of vias) { "
        "        const domain = highLowVoltageDomain(via.net); "
        "        if (!domain || via.diameterMil <= 0) continue; "
        "        highLowVoltageCandidates.push({ "
        "          kind: 'Via', "
        "          primitiveId: via.primitiveId, "
        "          net: via.net, layer: 'multi-layer', "
        "          xMil: via.x, yMil: via.y, "
        "          widthMil: via.diameterMil, "
        "          heightMil: via.diameterMil, "
        "          rotationDeg: 0, "
        "          voltageDomain: domain "
        "        }); "
        "      } "
        "    } "
        "    for (const via of vias) { "
        "      if (via.viaType !== 1) continue; "
        "      blindViaCount += 1; "
        "      dfmMap['blind|' + via.primitiveId] = { "
        "        kind: 'BlindVia', primitiveId: via.primitiveId, "
        "        net: via.net, layer: via.viaType, "
        "        blindViaName: via.blindViaName "
        "      }; "
        "    } "
        "  } "
        "} "
        "const findings = []; "
        "let skippedBlindPairs = 0; "
        "let analyzedPairs = 0; "
        "for (let i = 0; i < vias.length; i += 1) { "
        "  const a = vias[i]; "
        "  for (let j = i + 1; j < vias.length; j += 1) { "
        "    const b = vias[j]; "
        "    if (!a.net || !b.net || a.net === b.net || "
        "        a.diameterMil <= 0 || b.diameterMil <= 0) continue; "
        "    if (a.blindViaName || b.blindViaName) { "
        "      skippedBlindPairs += 1; "
        "      continue; "
        "    } "
        "    analyzedPairs += 1; "
        "    const centerMil = Math.hypot(a.x - b.x, a.y - b.y); "
        "    const gapMm = "
        "      (centerMil - (a.diameterMil + b.diameterMil) / 2) "
        "      * 0.0254; "
        "    if (gapMm >= identity.viaClearanceMm) continue; "
        "    findings.push({ "
        "      viaA: a, viaB: b, "
        "      centerDistanceMm: centerMil * 0.0254, "
        "      copperEdgeGapMm: gapMm "
        "    }); "
        "  } "
        "} "
        "    const pourResult = "
        "      await eda.pcb_PrimitivePour.getAll(); "
        "    const pourList = Array.isArray(pourResult) "
        "      ? pourResult "
        "      : (pourResult && Array.isArray(pourResult.value) "
        "          ? pourResult.value : []); "
        "    pourCount = pourList.length; "
        "    const pourNets = {}; "
        "    for (const pour of pourList) { "
        "      pourNets[pour.getState_PrimitiveId()] = "
        "        pour.getState_Net(); "
        "    } "
        "    const pouredResult = await "
        "      eda.pcb_PrimitivePoured.getAll(); "
        "    const pouredList = Array.isArray(pouredResult) "
        "      ? pouredResult "
        "      : (pouredResult && Array.isArray(pouredResult.value) "
        "          ? pouredResult.value : []); "
        "    pouredCount = pouredList.length; "
        "    for (const poured of pouredList) { "
        "      const primitiveId = poured.getState_PrimitiveId(); "
        "      const pourId = poured.getState_PourPrimitiveId(); "
        "      const pourNet = pourId ? pourNets[pourId] : ''; "
        "      if (!pourNet) "
        "        unmappedPouredCount += 1; "
        "      const layer = poured.getState_Layer(); "
        "      const fills = poured.getState_PourFills(); "
        "      const clearanceRings = []; "
        "      const clearanceStrokes = []; "
        "      let gridLineWidth = 0; "
        "      let clearancePourFailed = false; "
        "      const clearanceDomain = pourNet && "
        "        highLowVoltageConfig.enabled "
        "        ? highLowVoltageDomain(pourNet) : ''; "
        "      for (const fill of fills) { "
        "        if (!fill || !fill.path) continue; "
        "        const isGridFill = fill.fill === false; "
        "        const fillLineWidth = Number(fill.lineWidth || 0); "
        "        if (isGridFill) { "
        "          pouredGridFillCount += 1; "
        "          if (fillLineWidth > 0 && gridLineWidth <= 0) "
        "            gridLineWidth = fillLineWidth; "
        "        } "
        "        edgeCopperSurfaces.push({ "
        "          kind: 'Poured', "
        "          primitiveId, net: pourNet, layer, path: fill.path, "
        "          grid: isGridFill, "
        "          lineWidth: isGridFill ? fillLineWidth : 0 "
        "        }); "
        "        if (clearanceDomain) { "
        "          const rawSources = "
        "            highLowVoltagePathSources(fill.path); "
        "          if (!rawSources.length) "
        "            clearancePourFailed = true; "
        "          for (const rawSource of rawSources) { "
        "            const sampled = highLowVoltageSampleSource("
        "              rawSource, 2); "
        "            if (isGridFill) { "
        "              if (fillLineWidth > 0 && "
        "                  sampled.length >= 2) "
        "                clearanceStrokes.push(sampled); "
        "            } else if (sampled.length >= 3) { "
        "              clearanceRings.push(sampled); "
        "            } "
        "          } "
        "        } "
        "        if (pourNet) { "
        "          try { "
        "            for (const via of vias) { "
        "              if (!via.net || via.net === pourNet || "
        "                  via.blindViaName) continue; "
        "              const point = { x: via.x, y: via.y }; "
        "              const inside = eda.sys_Math.containsPoint("
        "                fill.path, point); "
        "              const boundaryMil = "
        "                eda.sys_Math.distanceToPoint("
        "                  fill.path, point); "
        "              const copperRadius = via.diameterMil / 2 + "
        "                (isGridFill ? fillLineWidth / 2 : 0); "
        "              const gapMm = inside "
        "                ? -(copperRadius) * 0.0254 "
        "                : (boundaryMil - copperRadius) * 0.0254; "
        "              if (gapMm >= identity.planeClearanceMm) "
        "                continue; "
        "              const key = via.primitiveId + '|' + "
        "                primitiveId + '|' + fill.id; "
        "              const finding = { "
        "                via, pourNet, pourId, layer, fillId: fill.id, "
        "                inside, "
        "                boundaryDistanceMm: "
        "                  boundaryMil * 0.0254, "
        "                copperEdgeGapMm: gapMm "
        "              }; "
        "              if (!planeMap[key] || gapMm < "
        "                  planeMap[key].copperEdgeGapMm) { "
        "                planeMap[key] = finding; "
        "              } "
        "            } "
        "          } catch (error) { "
        "            planeGeometrySkipped += 1; "
        "          } "
        "        } "
        "      } "
        "      if (clearanceDomain) { "
        "        if (clearanceStrokes.length && gridLineWidth > 0) { "
        "          highLowVoltageCandidates.push({ "
        "            kind: 'Pour', "
        "            primitiveId, "
        "            pourId: pourId || '', "
        "            net: pourNet, layer: String(layer), "
        "            strokePaths: clearanceStrokes, "
        "            strokeWidthMil: gridLineWidth, "
        "            geometryQuality: "
        "              'conservative-poured-grid-stroke-step-2mil', "
        "            voltageDomain: clearanceDomain "
        "          }); "
        "        } else if (clearanceRings.length) { "
        "          highLowVoltageCandidates.push({ "
        "            kind: 'Pour', "
        "            primitiveId, "
        "            pourId: pourId || '', "
        "            net: pourNet, layer: String(layer), "
        "            rings: clearanceRings, "
        "            geometryQuality: "
        "              'sampled-poured-boundary-step-2mil', "
        "            voltageDomain: clearanceDomain "
        "          }); "
        "        } else if (clearancePourFailed || fills.length) { "
        "          highLowVoltageUnsupportedObjects += 1; "
        "        } "
        "      } "
        "    } "
        "    const primitiveFillResult = await "
        "      eda.pcb_PrimitiveFill.getAll(); "
        "    const primitiveFillList = Array.isArray(primitiveFillResult) "
        "      ? primitiveFillResult "
        "      : (primitiveFillResult && "
        "         Array.isArray(primitiveFillResult.value) "
        "          ? primitiveFillResult.value : []); "
        "    primitiveFillCount = primitiveFillList.length; "
        "    for (const primitiveFill of primitiveFillList) { "
        "      if (!primitiveFill) continue; "
        "      const layerValue = Number("
        "        primitiveFill.getState_Layer()); "
        "      const copperFillLayer = layerValue === 1 || "
        "        layerValue === 2 || layerValue === 12 || "
        "        (layerValue >= 15 && layerValue <= 44); "
        "      if (!copperFillLayer) continue; "
        "      const primitiveId = "
        "        primitiveFill.getState_PrimitiveId(); "
        "      const net = primitiveFill.getState_Net ? "
        "        (primitiveFill.getState_Net() || '') : ''; "
        "      const rawFillMode = "
        "        primitiveFill.getState_FillMode ? "
        "          Number(primitiveFill.getState_FillMode()) : 0; "
        "      const fillMode = Number.isFinite(rawFillMode) "
        "        ? rawFillMode : 0; "
        "      if (fillMode !== 0 && fillMode !== 1 && "
        "          fillMode !== 2) { "
        "        primitiveFillUnsupportedCount += 1; "
        "        continue; "
        "      } "
        "      let complexPolygon = null; "
        "      try { "
        "        complexPolygon = "
        "          primitiveFill.getState_ComplexPolygon(); "
        "      } catch (error) { "
        "        complexPolygon = null; "
        "      } "
        "      if (!complexPolygon) { "
        "        primitiveFillUnsupportedCount += 1; "
        "        continue; "
        "      } "
        "      edgeCopperSurfaces.push({ "
        "        kind: 'Fill', primitiveId, net, layer: layerValue, "
        "        path: complexPolygon, grid: false, lineWidth: 0, "
        "        fillMode, envelope: fillMode === 1 "
        "      }); "
        "      if (!highLowVoltageConfig.enabled) continue; "
        "      const domain = highLowVoltageDomain(net); "
        "      if (!domain) continue; "
        "      const rawSources = "
        "        highLowVoltagePathSources(complexPolygon); "
        "      const rings = []; "
        "      for (const rawSource of rawSources) { "
        "        const sampled = highLowVoltageSampleSource("
        "          rawSource, 2); "
        "        if (sampled.length >= 3) rings.push(sampled); "
        "      } "
        "      if (!rings.length) { "
        "        primitiveFillUnsupportedCount += 1; "
        "        highLowVoltageUnsupportedObjects += 1; "
        "        continue; "
        "      } "
        "      highLowVoltageCandidates.push({ "
        "        kind: 'Fill', primitiveId, net, "
        "        layer: String(layerValue), rings, "
        "        geometryQuality: fillMode === 1 "
        "          ? 'conservative-primitive-fill-mesh-"
        "envelope-step-2mil' "
        "          : 'sampled-primitive-fill-boundary-step-2mil', "
        "        voltageDomain: domain "
        "      }); "
        "    } "
        "    const outlineResult = await "
        "      eda.pcb_PrimitivePolyline.getAll(); "
        "    const outlineList = Array.isArray(outlineResult) "
        "      ? outlineResult "
        "      : (outlineResult && Array.isArray(outlineResult.value) "
        "          ? outlineResult.value : []); "
        "    const boardPolygons = []; "
        "    let invalidBoardOutlineCount = 0; "
        "    const outlineSources = []; "
        "    for (const outline of outlineList) { "
        "      if (outline.getState_Layer() !== 11) continue; "
        "      try { "
        "        const polygon = outline.getState_Polygon(); "
        "        const source = polygon ? polygon.getSource() : null; "
        "        if (!Array.isArray(source) || source.length < 5) { "
        "          invalidBoardOutlineCount += 1; "
        "          continue; "
        "        } "
        "        const start = [source[0], source[1]]; "
        "        const end = [source[source.length - 2], "
        "          source[source.length - 1]]; "
        "        outlineSources.push({ source, start, end }); "
        "      } catch (error) { "
        "        invalidBoardOutlineCount += 1; "
        "      } "
        "    } "
        "    const pointDistance = (a, b) => "
        "      Math.hypot(a[0] - b[0], a[1] - b[1]); "
        "    while (outlineSources.length) { "
        "      const first = outlineSources.shift(); "
        "      const merged = first.source.slice(); "
        "      let currentEnd = first.end; "
        "      let changed = true; "
        "      while (changed && outlineSources.length) { "
        "        changed = false; "
        "        for (let i = 0; i < outlineSources.length; i += 1) { "
        "          const candidate = outlineSources[i]; "
        "          if (pointDistance(currentEnd, candidate.start) <= 10) { "
        "            outlineSources.splice(i, 1); "
        "            merged.push(...candidate.source.slice(2)); "
        "            currentEnd = candidate.end; "
        "            changed = true; "
        "            break; "
        "          } "
        "          if (pointDistance(currentEnd, candidate.end) <= 10) { "
        "            const command = candidate.source[2]; "
        "            if (command === 'L') { "
        "              merged.push('L', candidate.start[0], "
        "                candidate.start[1]); "
        "            } else if (command === 'CARC') { "
        "              merged.push('CARC', -Number(candidate.source[3]), "
        "                candidate.start[0], candidate.start[1]); "
        "            } else { "
        "              continue; "
        "            } "
        "            outlineSources.splice(i, 1); "
        "            currentEnd = candidate.start; "
        "            changed = true; "
        "            break; "
        "          } "
        "        } "
        "      } "
        "      try { "
        "        if (pointDistance(currentEnd, first.start) <= 10) { "
        "          const polygon = eda.pcb_MathPolygon.createPolygon(merged); "
        "          if (polygon) boardPolygons.push(polygon); "
        "          else invalidBoardOutlineCount += 1; "
        "        } else { "
        "          invalidBoardOutlineCount += 1; "
        "        } "
        "      } catch (error) { "
        "        invalidBoardOutlineCount += 1; "
        "      } "
        "    } "
        "    boardOutlineCount = boardPolygons.length; "
        "    const boardEdgeEligible = boardOutlineCount === 1 && "
        "      invalidBoardOutlineCount === 0; "
        "    const boardEdgeSkipReason = boardEdgeEligible ? '' : "
        "      (invalidBoardOutlineCount > 0 "
        "        ? 'invalid outline geometry: ' + "
        "          invalidBoardOutlineCount + ' primitive(s)' "
        "        : 'multiple outline primitives require topology merge'); "
        "    const insideBoard = point => { "
        "      if (!boardEdgeEligible) return true; "
        "      try { "
        "        return boardPolygons.some(p => "
        "          eda.sys_Math.containsPoint(p, point)); "
        "      } catch (error) { "
        "        return true; "
        "      } "
        "    }; "
        "    const edgeDistance = point => { "
        "      if (!boardEdgeEligible) return Infinity; "
        "      try { "
        "        if (!insideBoard(point)) return 0; "
        "        const directions = [ "
        "          [1, 0], [-1, 0], [0, 1], [0, -1] "
        "        ]; "
        "        let nearest = Infinity; "
        "        for (const direction of directions) { "
        "          let low = 0; "
        "          let high = 100000; "
        "          for (let i = 0; i < 24; i += 1) { "
        "            const middle = (low + high) / 2; "
        "            const testPoint = { "
        "              x: point.x + direction[0] * middle, "
        "              y: point.y + direction[1] * middle "
        "            }; "
        "            if (insideBoard(testPoint)) low = middle; "
        "            else high = middle; "
        "          } "
        "          nearest = Math.min(nearest, low); "
        "        } "
        "        return nearest; "
        "      } catch (error) { "
        "        return Infinity; "
        "      } "
        "    }; "
        "    const edgeFinding = (kind, primitiveId, net, layer, "
        "        inside, nearestEdgeMil, copperRadiusMil, quality, extra) => { "
        "      if (!boardEdgeEligible) return; "
        "      const gapMm = inside "
        "        ? (nearestEdgeMil - copperRadiusMil) * 0.0254 "
        "        : -(copperRadiusMil * 0.0254); "
        "      if (inside && gapMm >= identity.boardEdgeClearanceMm) "
        "        return; "
        "      const key = kind + '|' + primitiveId; "
        "      const finding = Object.assign({ "
        "        kind, primitiveId, net, layer, insideBoard: inside, "
        "        nearestEdgeMm: nearestEdgeMil * 0.0254, "
        "        copperRadiusMm: copperRadiusMil * 0.0254, "
        "        copperEdgeGapMm: gapMm, measurementQuality: quality "
        "      }, extra || {}); "
        "      if (!edgeMap[key] || gapMm < edgeMap[key].copperEdgeGapMm) "
        "        edgeMap[key] = finding; "
        "    }; "
        "    if (true) { "
        "      for (const via of vias) { "
        "        if (!via.net || via.diameterMil <= 0) continue; "
        "        const point = { x: via.x, y: via.y }; "
        "        edgeFinding('Via', via.primitiveId, via.net, "
        "          'through', insideBoard(point), edgeDistance(point), "
        "          via.diameterMil / 2, 'via-circle', "
        "          { xMil: via.x, yMil: via.y, "
        "            diameterMil: via.diameterMil }); "
        "      } "
        "      const lineResult = await eda.pcb_PrimitiveLine.getAll(); "
        "      const lineList = Array.isArray(lineResult) "
        "        ? lineResult "
        "        : (lineResult && Array.isArray(lineResult.value) "
        "            ? lineResult.value : []); "
        "      trackCount = lineList.length; "
        "      for (const line of lineList) { "
        "        const net = line.getState_Net(); "
        "        const width = line.getState_LineWidth(); "
        "        if (!net || width <= 0) continue; "
        "        if (width < 5.9055) { "
        "          thinTraceCount += 1; "
        "          dfmMap['thin|' + line.getState_PrimitiveId()] = { "
        "            kind: 'ThinTrace', "
        "            primitiveId: line.getState_PrimitiveId(), "
        "            net, layer: line.getState_Layer(), "
        "            widthMil: width, widthMm: width * 0.0254, "
        "            requiredMinWidthMm: 0.15 "
        "          }; "
        "        } "
        "        const upperNet = net.toUpperCase(); "
        "        const isPowerNet = "
        "          upperNet.includes('VCC') || "
        "          upperNet.includes('VDD') || "
        "          upperNet.includes('VIN') || "
        "          upperNet.includes('VBAT') || "
        "          upperNet.includes('VBUS') || "
        "          /^[0-9]+V[0-9]+/.test(upperNet); "
        "        if (isPowerNet && width < 7.874) { "
        "          powerTraceTooNarrowCount += 1; "
        "          dfmMap['power-thin|' + "
        "            line.getState_PrimitiveId()] = { "
        "            kind: 'PowerTraceTooNarrow', "
        "            primitiveId: line.getState_PrimitiveId(), "
        "            net, layer: line.getState_Layer(), "
        "            widthMil: width, widthMm: width * 0.0254, "
        "            requiredMinWidthMm: 0.2 "
        "          }; "
        "        } "
        "        const x1 = line.getState_StartX(); "
        "        const y1 = line.getState_StartY(); "
        "        const x2 = line.getState_EndX(); "
        "        const y2 = line.getState_EndY(); "
        "        if (highLowVoltageConfig.enabled) { "
        "          const domain = highLowVoltageDomain(net); "
        "          if (domain) { "
        "            highLowVoltageCandidates.push({ "
        "              kind: 'Track', "
        "              primitiveId: line.getState_PrimitiveId(), "
        "              net, layer: String(line.getState_Layer()), "
        "              xMil: x1, yMil: y1, "
        "              x2Mil: x2, y2Mil: y2, "
        "              widthMil: width, heightMil: width, "
        "              rotationDeg: 0, "
        "              voltageDomain: domain "
        "            }); "
        "          } "
        "        } "
        "        const length = Math.hypot(x2 - x1, y2 - y1); "
        "        netTrackLengthMil[net] = "
        "          (netTrackLengthMil[net] || 0) + length; "
        "        const samples = Math.max(2, "
        "          Math.min(5, Math.ceil(length / 5))); "
        "        let inside = true; "
        "        let nearest = Infinity; "
        "        for (let k = 0; k <= samples; k += 1) { "
        "          const t = k / samples; "
        "          const point = { x: x1 + (x2 - x1) * t, "
        "            y: y1 + (y2 - y1) * t }; "
        "          inside = inside && insideBoard(point); "
        "          nearest = Math.min(nearest, edgeDistance(point)); "
        "        } "
        "        edgeFinding('Track', line.getState_PrimitiveId(), net, "
        "          line.getState_Layer(), inside, nearest, width / 2, "
        "          'sampled-centerline', "
        "          { start: { x: x1, y: y1 }, end: { x: x2, y: y2 }, "
        "            lineWidthMil: width }); "
        "      } "
        "      const arcResult = await eda.pcb_PrimitiveArc.getAll(); "
        "      const arcList = Array.isArray(arcResult) "
        "        ? arcResult "
        "        : (arcResult && Array.isArray(arcResult.value) "
        "            ? arcResult.value : []); "
        "      arcCount = arcList.length; "
        "      if (highLowVoltageConfig.enabled) { "
        "        for (const arc of arcList) { "
        "          const net = arc.getState_Net ? "
        "            arc.getState_Net() : ''; "
        "          const width = Number(arc.getState_LineWidth()); "
        "          if (!net || !Number.isFinite(width) || "
        "              width <= 0) continue; "
        "          const layer = Number(arc.getState_Layer()); "
        "          const copperLayer = layer === 1 || layer === 2 || "
        "            (layer >= 15 && layer <= 44); "
        "          if (!copperLayer) continue; "
        "          const domain = highLowVoltageDomain(net); "
        "          if (!domain) continue; "
        "          const x1 = Number(arc.getState_StartX()); "
        "          const y1 = Number(arc.getState_StartY()); "
        "          const x2 = Number(arc.getState_EndX()); "
        "          const y2 = Number(arc.getState_EndY()); "
        "          const arcAngleDeg = "
        "            Number(arc.getState_ArcAngle()); "
        "          highLowVoltageCandidates.push({ "
        "            kind: 'Arc', "
        "            primitiveId: arc.getState_PrimitiveId(), "
        "            net, layer: String(layer), "
        "            xMil: x1, yMil: y1, "
        "            x2Mil: x2, y2Mil: y2, "
        "            widthMil: width, heightMil: width, "
        "            rotationDeg: 0, "
        "            arcAngleDeg, "
        "            voltageDomain: domain "
        "          }); "
        "        } "
        "      } "
        "      const diffPairKeys = {}; "
        "      const netNames = Object.keys(netTrackLengthMil); "
        "      for (const net of netNames) { "
        "        const upper = net.toUpperCase(); "
        "        let counterpart = null; "
        "        if (upper.endsWith('+')) { "
        "          counterpart = net.slice(0, -1) + '-'; "
        "        } else if (upper.endsWith('-')) { "
        "          counterpart = net.slice(0, -1) + '+'; "
        "        } else if (upper === 'DP') { "
        "          counterpart = netNames.find(n => "
        "            n.toUpperCase() === 'DM') || null; "
        "        } else if (upper === 'DM') { "
        "          counterpart = netNames.find(n => "
        "            n.toUpperCase() === 'DP') || null; "
        "        } else if (upper.endsWith('_P')) { "
        "          counterpart = net.slice(0, -2) + '_N'; "
        "        } else if (upper.endsWith('_N')) { "
        "          counterpart = net.slice(0, -2) + '_P'; "
        "        } "
        "        if (!counterpart || "
        "            !(counterpart in netTrackLengthMil)) continue; "
        "        const key = [net, counterpart].sort().join('|'); "
        "        if (diffPairKeys[key]) continue; "
        "        diffPairKeys[key] = true; "
        "        const lengthA = netTrackLengthMil[net]; "
        "        const lengthB = netTrackLengthMil[counterpart]; "
        "        const skewMil = Math.abs(lengthA - lengthB); "
        "        if (skewMil <= identity.diffPairSkewMil) continue; "
        "        diffPairDiagnostics += 1; "
        "        dfmMap['diff-pair|' + key] = { "
        "          kind: 'DiffPairLengthMismatch', "
        "          primitiveId: key, "
        "          netA: net, netB: counterpart, "
        "          lengthAMil: lengthA, lengthBMil: lengthB, "
        "          skewMil, skewMm: skewMil * 0.0254, "
        "          requiredSkewMil: identity.diffPairSkewMil, "
        "          measurementQuality: 'track-lines-only' "
        "        }; "
        "      } "
        "      const padResult = await eda.pcb_PrimitivePad.getAll(); "
        "      const padList = Array.isArray(padResult) "
        "        ? padResult "
        "        : (padResult && Array.isArray(padResult.value) "
        "            ? padResult.value : []); "
        "      padCount = padList.length; "
        "      const pcbComponentResult = await "
        "        eda.pcb_PrimitiveComponent.getAll(); "
        "      const pcbComponentList = "
        "        Array.isArray(pcbComponentResult) "
        "          ? pcbComponentResult "
        "          : (pcbComponentResult && "
        "             Array.isArray(pcbComponentResult.value) "
        "              ? pcbComponentResult.value : []); "
        "      const componentOwnerById = {}; "
        "      const padOwnerById = {}; "
        "      const padOwnerByCompositeId = {}; "
        "      for (const component of pcbComponentList) { "
        "        const designator = "
        "          component.getState_Designator ? "
        "            component.getState_Designator() : ''; "
        "        const componentName = "
        "          component.getState_Name ? "
        "            component.getState_Name() : ''; "
        "        const componentId = "
        "          typeof component.getState_PrimitiveId === 'function' "
        "            ? component.getState_PrimitiveId() "
        "            : (component.primitiveId || component.id || ''); "
        "        if (componentId) { "
        "          componentOwnerById[componentId] = { "
        "            designator, componentName "
        "          }; "
        "        } "
        "        const pads = "
        "          (component.getState_Pads ? "
        "            component.getState_Pads() : []) || []; "
        "        for (const pad of pads) { "
        "          const padKey = "
        "            (typeof pad.getState_PrimitiveId === 'function' "
        "              ? pad.getState_PrimitiveId() "
        "              : (pad.primitiveId || pad.uniqueId || "
        "                 pad.id || pad.padId || '')); "
        "          if (!padKey) continue; "
        "          const ownerValue = { "
        "            designator, componentName, "
        "            padNumber: pad.padNumber || '' "
        "          }; "
        "          padOwnerById[padKey] = ownerValue; "
        "          if (componentId) { "
        "            padOwnerByCompositeId[ "
        "              String(componentId) + String(padKey) "
        "            ] = ownerValue; "
        "          } "
        "        } "
        "      } "
        "      const padPositionById = {}; "
        "      for (const pad of padList) { "
        "        padPositionById[pad.getState_PrimitiveId()] = { "
        "          x: pad.getState_X(), y: pad.getState_Y() "
        "        }; "
        "      } "
        "      const resolvePadOwner = (pad, padId) => { "
        "        let owner = "
        "          padOwnerByCompositeId[String(padId)] || "
        "          padOwnerById[padId] || "
        "          padOwnerById[pad.primitiveId] || null; "
        "        if (owner) return owner; "
        "        const candidateMethods = [ "
        "          'getState_ComponentPrimitiveId', "
        "          'getState_ComponentId', "
        "          'getState_OwnerPrimitiveId', "
        "          'getState_ParentPrimitiveId' "
        "        ]; "
        "        for (const method of candidateMethods) { "
        "          if (typeof pad[method] !== 'function') continue; "
        "          const componentId = pad[method](); "
        "          if (componentId && "
        "              componentOwnerById[componentId]) { "
        "            return componentOwnerById[componentId]; "
        "          } "
        "        } "
        "        const candidateIds = [ "
        "          pad.componentPrimitiveId, pad.componentId, "
        "          pad.ownerPrimitiveId, pad.parentPrimitiveId "
        "        ]; "
        "        for (const componentId of candidateIds) { "
        "          if (componentId && "
        "              componentOwnerById[componentId]) { "
        "            return componentOwnerById[componentId]; "
        "          } "
        "        } "
        "        return {}; "
        "      }; "
        "      const isPowerNetName = raw => { "
        "        const name = String(raw || '').toUpperCase(); "
        "        return name.includes('VCC') || name.includes('VDD') || "
        "          name.includes('VIN') || name.includes('VBAT') || "
        "          name.includes('VBUS') || /^[0-9]+V[0-9]+/.test(name); "
        "      }; "
        "      const isGroundNetName = raw => { "
        "        const name = String(raw || '').toUpperCase(); "
        "        return name === '0V' || name.includes('GND'); "
        "      }; "
        "      const schematicDesignatorSet = "
        "        new Set(identity.schematicDesignators || []); "
        "      const capacitors = []; "
        "      const powerConsumers = []; "
        "      for (const component of pcbComponentList) { "
        "        const designator = component.getState_Designator "
        "          ? component.getState_Designator() : ''; "
        "        if (!designator) continue; "
        "        let componentName = component.getState_Name "
        "          ? component.getState_Name() : ''; "
        "        let pcbProperties = {}; "
        "        if (!schematicDesignatorSet.has(designator) && "
        "            typeof eda.pcb_PrimitiveComponent.get === 'function') { "
        "          try { "
        "            const componentId = "
        "              typeof component.getState_PrimitiveId === 'function' "
        "                ? component.getState_PrimitiveId() "
        "                : component.primitiveId; "
        "            const detail = await eda.pcb_PrimitiveComponent.get( "
        "              Object.assign({}, identity, "
        "                { primitiveId: componentId })); "
        "            const detailValue = "
        "              detail && detail.value !== undefined "
        "                ? detail.value : detail; "
        "            if (detailValue && "
        "                detailValue.properties && "
        "                typeof detailValue.properties === 'object') { "
        "              pcbProperties = detailValue.properties; "
        "            } "
        "            const candidateValues = [ "
        "              pcbProperties.Value, pcbProperties.value, "
        "              pcbProperties.Name, pcbProperties.DeviceName, "
        "              pcbProperties.Device, "
        "              pcbProperties['Manufacturer Part'] "
        "            ]; "
        "            const resolvedName = candidateValues.find(value => "
        "              typeof value === 'string' && value.trim() && "
        "              !/^=\\{.*\\}$/.test(value.trim())); "
        "            if (resolvedName) componentName = resolvedName.trim(); "
        "          } catch (error) {} "
        "        } "
        "        const componentX = component.getState_X(); "
        "        const componentY = component.getState_Y(); "
        "        const componentPads = "
        "          (component.getState_Pads ? "
        "            component.getState_Pads() : []) || []; "
        "        const componentNets = [...new Set("
        "          componentPads.map(pad => pad.net).filter(Boolean))]; "
        "        if (!schematicDesignatorSet.has(designator)) { "
        "          pcbOrphanComponents.push({ "
        "            designator, componentName, "
        "            xMil: componentX, yMil: componentY, "
        "            xMm: componentX * 0.0254, "
        "            yMm: componentY * 0.0254, "
        "            padCount: componentPads.length, "
        "            netCount: componentNets.length, "
        "            nets: componentNets, "
        "            pcbProperties: { "
        "              Value: pcbProperties.Value || '', "
        "              Name: pcbProperties.Name || '', "
        "              Device: pcbProperties.Device || '', "
        "              DeviceName: pcbProperties.DeviceName || '', "
        "              manufacturerPart: "
        "                pcbProperties['Manufacturer Part'] || '' "
        "            } "
        "          }); "
        "        } "
        "        const pads = componentPads.map(pad => { "
        "          const position = padPositionById[pad.primitiveId]; "
        "          return { "
        "            padNumber: pad.padNumber, net: pad.net, "
        "            x: position ? position.x : componentX, "
        "            y: position ? position.y : componentY "
        "          }; "
        "        }); "
        "        const powerPads = pads.filter("
        "          pad => isPowerNetName(pad.net)); "
        "        const hasGround = pads.some("
        "          pad => isGroundNetName(pad.net)); "
        "        const lowerName = String(componentName || '').toLowerCase(); "
        "        const isCapacitor = /^C\\d/i.test(designator) || "
        "          lowerName.includes('capacitor') || "
        "          lowerName.includes('cap_'); "
        "        if (isCapacitor && powerPads.length && hasGround) { "
        "          const schematicValue = "
        "            (identity.schematicValues || {})[designator] || ''; "
        "          capacitors.push({ "
        "            designator, componentName, "
        "            schematicValue, powerPads "
        "          }); "
        "        } "
        "        if (powerPads.length && "
        "            (/^(U\\d|IC\\d)/i.test(designator) || "
        "             lowerName.includes('esp32') || "
        "             lowerName.includes('stm32'))) { "
        "          powerConsumers.push({ "
        "            designator, componentName, powerPads "
        "          }); "
        "        } "
        "      } "
        "      const radiusMil = identity.decouplingRadiusMm / 0.0254; "
        "      for (const consumer of powerConsumers) { "
        "        const nets = [...new Set("
        "          consumer.powerPads.map(pad => pad.net))]; "
        "        for (const net of nets) { "
        "          const capsForNet = capacitors.filter(cap => "
        "            cap.powerPads.some(pad => pad.net === net)); "
        "          if (!capsForNet.length) continue; "
        "          let nearest = Infinity; "
        "          let nearestCap = null; "
        "          let nearestConsumerPad = null; "
        "          for (const pad of consumer.powerPads.filter("
        "              item => item.net === net)) { "
        "            for (const cap of capsForNet) { "
        "              for (const capPad of cap.powerPads.filter("
        "                  item => item.net === net)) { "
        "                const distance = Math.hypot("
        "                  pad.x - capPad.x, pad.y - capPad.y); "
        "                if (distance < nearest) { "
        "                  nearest = distance; "
        "                  nearestCap = cap; "
        "                  nearestConsumerPad = pad; "
        "                } "
        "              } "
        "            } "
        "          } "
        "          if (!Number.isFinite(nearest) || "
        "              nearest <= radiusMil) continue; "
        "          pcbDecouplingTooFarCount += 1; "
        "          const key = 'pcb-decouple|' + consumer.designator + "
        "            '|' + net; "
        "          dfmMap[key] = { "
        "            kind: 'PcbDecouplingTooFar', "
        "            net, consumer: consumer.designator, "
        "            consumerName: consumer.componentName, "
        "            consumerPin: nearestConsumerPad.padNumber, "
        "            nearestCapacitor: nearestCap.designator, "
        "            nearestCapacitorValue: "
        "              nearestCap.schematicValue || "
        "              nearestCap.componentName, "
        "            nearestCapacitorPin: "
        "              nearestCap.powerPads.find("
        "                pad => pad.net === net).padNumber, "
        "            distanceMm: nearest * 0.0254, "
        "            radiusMm: identity.decouplingRadiusMm, "
        "            coordinateUnit: 'mil' "
        "          }; "
        "        } "
        "      } "
        "      for (const pad of padList) { "
        "        const shape = pad.getState_Pad(); "
        "        if (!Array.isArray(shape) || shape.length < 3) { "
        "          unsupportedPadCount += 1; "
        "          continue; "
        "        } "
        "        let radius = 0; "
        "        if (shape[0] === 'NGON') { "
        "          radius = Number(shape[1]) / 2; "
        "        } else if (shape[0] === 'ELLIPSE' || "
        "                   shape[0] === 'OVAL' || "
        "                   shape[0] === 'RECT') { "
        "          radius = Math.hypot(Number(shape[1]), "
        "            Number(shape[2])) / 2; "
        "        } else { "
        "          unsupportedPadCount += 1; "
        "          continue; "
        "        } "
        "        if (!Number.isFinite(radius) || radius <= 0) { "
        "          unsupportedPadCount += 1; "
        "          continue; "
        "        } "
        "        const point = { x: pad.getState_X(), "
        "          y: pad.getState_Y() }; "
        "        const net = pad.getState_Net ? pad.getState_Net() : ''; "
        "        for (const via of vias) { "
        "        const rotation = "
        "          (pad.getState_Rotation ? "
        "            pad.getState_Rotation() : 0) * Math.PI / 180; "
        "        const pdx = via.x - point.x; "
        "        const pdy = via.y - point.y; "
        "        const localX = pdx * Math.cos(rotation) + "
        "          pdy * Math.sin(rotation); "
        "        const localY = -pdx * Math.sin(rotation) + "
        "          pdy * Math.cos(rotation); "
        "        let insidePad = false; "
        "        const width = Number(shape[1]); "
        "        const height = Number(shape[2]); "
        "        if (shape[0] === 'ELLIPSE') { "
        "          insidePad = width > 0 && height > 0 && "
        "            (localX * localX) / (width * width / 4) + "
        "            (localY * localY) / (height * height / 4) <= 1; "
        "        } else if (shape[0] === 'NGON') { "
        "          insidePad = Math.hypot(pdx, pdy) <= width / 2; "
        "        } else if (shape[0] === 'RECT' || "
        "                   shape[0] === 'OVAL') { "
        "          insidePad = Math.abs(localX) <= width / 2 && "
        "            Math.abs(localY) <= height / 2; "
        "        } "
        "        if (insidePad) { "
        "          viaInPadCount += 1; "
        "          const padId = pad.getState_PrimitiveId(); "
        "          const key = 'viapad|' + padId; "
        "          if (!dfmMap[key]) { "
        "            let owner = "
        "              padOwnerByCompositeId[String(padId)] || "
        "              padOwnerById[padId] || "
        "              padOwnerById[pad.primitiveId] || null; "
        "            if (!owner) { "
        "              const candidateMethods = [ "
        "                'getState_ComponentPrimitiveId', "
        "                'getState_ComponentId', "
        "                'getState_OwnerPrimitiveId', "
        "                'getState_ParentPrimitiveId' "
        "              ]; "
        "              for (const method of candidateMethods) { "
        "                if (typeof pad[method] !== 'function') continue; "
        "                const componentId = pad[method](); "
        "                if (componentId && "
        "                    componentOwnerById[componentId]) { "
        "                  owner = componentOwnerById[componentId]; "
        "                  break; "
        "                } "
        "              } "
        "            } "
        "            if (!owner) { "
        "              const candidateIds = [ "
        "                pad.componentPrimitiveId, pad.componentId, "
        "                pad.ownerPrimitiveId, pad.parentPrimitiveId "
        "              ]; "
        "              for (const componentId of candidateIds) { "
        "                if (componentId && "
        "                    componentOwnerById[componentId]) { "
        "                  owner = componentOwnerById[componentId]; "
        "                  break; "
        "                } "
        "              } "
        "            } "
        "            const padOwnerResolved = "
        "              Boolean(owner && owner.designator); "
        "            owner = owner || {}; "
        "            const rotationDeg = "
        "              pad.getState_Rotation ? "
        "                pad.getState_Rotation() : 0; "
        "            dfmMap[key] = { "
        "              kind: 'ViaInPad', padId, "
        "              padDesignator: owner.designator || '', "
        "              padNumber: owner.padNumber || '', "
        "              padComponentName: owner.componentName || '', "
        "              padOwnerResolved, "
        "              padAssociation: padOwnerResolved "
        "                ? 'component-pad' : 'unresolved-pad', "
        "              padNet: net, "
        "              padLayer: pad.getState_Layer(), "
        "              padShape: shape, rotationDeg, "
        "              xMil: point.x, yMil: point.y, "
        "              xMm: point.x * 0.0254, "
        "              yMm: point.y * 0.0254, "
        "              viaCount: 0, viaIds: [] "
        "            }; "
        "          } "
        "          dfmMap[key].viaCount += 1; "
        "          dfmMap[key].viaIds.push(via.primitiveId); "
        "        } "
        "        } "
        "        edgeFinding('Pad', pad.getState_PrimitiveId(), net, "
        "          pad.getState_Layer(), insideBoard(point), "
        "          edgeDistance(point), radius, 'conservative-pad-bounds', "
        "          { xMil: point.x, yMil: point.y, padShape: shape }); "
        "      } "
        "      if (highLowVoltageConfig.enabled) { "
        "        for (const pad of padList) { "
        "          const net = pad.getState_Net ? "
        "            pad.getState_Net() : ''; "
        "          const domain = highLowVoltageDomain(net); "
        "          if (!domain) continue; "
        "          const rawShape = pad.getState_Pad(); "
        "          if (!Array.isArray(rawShape) || "
        "              rawShape.length < 3) { "
        "            highLowVoltageUnsupportedObjects += 1; "
        "            continue; "
        "          } "
        "          const padShape = String(rawShape[0]).toUpperCase(); "
        "          const padWidth = Number(rawShape[1]); "
        "          const padHeight = padShape === 'NGON' "
        "            ? padWidth : Number(rawShape[2]); "
        "          const rawPadSides = padShape === 'NGON' "
        "            ? Number(rawShape[2]) : 0; "
        "          const padSides = padShape === 'NGON' && "
        "            Number.isInteger(rawPadSides) && "
        "            rawPadSides > 2 ? rawPadSides : 0; "
        "          const padCornerRound = padShape === 'RECT' "
        "            ? Number(rawShape[3] || 0) : 0; "
        "          if (!Number.isFinite(padWidth) || "
        "              !Number.isFinite(padHeight) || "
        "              padWidth <= 0 || padHeight <= 0) { "
        "            highLowVoltageUnsupportedObjects += 1; "
        "            continue; "
        "          } "
        "          const padId = pad.getState_PrimitiveId(); "
        "          const owner = resolvePadOwner(pad, padId); "
        "          const rotation = pad.getState_Rotation "
        "            ? Number(pad.getState_Rotation()) : 0; "
        "          highLowVoltageCandidates.push({ "
        "            kind: 'Pad', primitiveId: padId, net, "
        "            layer: String(pad.getState_Layer()), "
        "            designator: owner.designator || '', "
        "            componentName: owner.componentName || '', "
        "            padNumber: owner.padNumber === undefined || "
        "              owner.padNumber === null "
        "              ? '' : String(owner.padNumber), "
        "            padShape, "
        "            padCornerRound: "
        "              Number.isFinite(padCornerRound) "
        "              ? padCornerRound : 0, "
        "            padSides, "
        "            xMil: pad.getState_X(), "
        "            yMil: pad.getState_Y(), "
        "            widthMil: padWidth, "
        "            heightMil: padHeight, "
        "            rotationDeg: Number.isFinite(rotation) "
        "              ? rotation : 0, "
        "            voltageDomain: domain "
        "          }); "
        "        } "
        "      } "
        "      for (const surface of edgeCopperSurfaces) { "
        "        let inside = true; "
        "        let nearest = Infinity; "
        "        let pointCount = 0; "
        "        let polygonCount = 0; "
        "        let polygons = []; "
        "        try { "
        "          polygons = surface.path.toPolygon() || []; "
        "        } catch (error) { "
        "          polygons = []; "
        "        } "
        "        for (const polygon of polygons) { "
        "          polygonCount += 1; "
        "          try { "
        "            const points = polygon.discretize({ step: 5 }); "
        "            for (const point of points) { "
        "              pointCount += 1; "
        "              inside = inside && insideBoard(point); "
        "              nearest = Math.min(nearest, "
        "                edgeDistance(point)); "
        "            } "
        "          } catch (error) { "
        "            continue; "
        "          } "
        "        } "
        "        if (!pointCount) { "
        "          const rawSources = "
        "            highLowVoltagePathSources(surface.path); "
        "          for (const rawSource of rawSources) { "
        "            const sampled = highLowVoltageDensify("
        "              highLowVoltageSampleSource(rawSource, 5), 5); "
        "            for (const point of sampled) { "
        "              pointCount += 1; "
        "              inside = inside && insideBoard(point); "
        "              nearest = Math.min(nearest, "
        "                edgeDistance(point)); "
        "            } "
        "          } "
        "        } "
        "        if (!pointCount || !Number.isFinite(nearest)) { "
        "          pouredEdgeCheckSkipped += 1; "
        "          continue; "
        "        } "
        "        const gridFill = Boolean(surface.grid); "
        "        const lineWidth = Number(surface.lineWidth || 0); "
        "        const samplingMarginMil = 3; "
        "        const copperRadiusMil = "
        "          (gridFill && lineWidth > 0 ? lineWidth / 2 : 0) + "
        "          samplingMarginMil; "
        "        const quality = surface.kind === 'Fill' "
        "          ? (surface.envelope "
        "              ? 'conservative-primitive-fill-mesh-"
        "envelope-step-5mil' "
        "              : 'sampled-primitive-fill-boundary-step-5mil') "
        "          : (gridFill "
        "              ? 'conservative-poured-grid-stroke-step-5mil' "
        "              : 'sampled-poured-boundary-step-5mil'); "
        "        edgeFinding(surface.kind === 'Fill' ? 'Fill' : 'Poured', "
        "          surface.primitiveId, surface.net, surface.layer, "
        "          inside, nearest, copperRadiusMil, quality, "
        "          { sampledBoundaryPointCount: pointCount, "
        "            polygonCount, gridFill, "
        "            fillMode: surface.fillMode, "
        "            envelope: Boolean(surface.envelope), "
        "            lineWidthMil: lineWidth, "
        "            samplingMarginMil }); "
        "      } "
        "      for (const finding of Object.values(dfmMap)) { "
        "        if (finding.kind !== 'ViaInPad') continue; "
        "        finding.viaPattern = "
        "          finding.viaCount > 1 ? 'array' : 'single'; "
        "        const padNet = String(finding.padNet || ''); "
        "        finding.netClass = !padNet ? 'no-net' : "
        "          (isGroundNetName(padNet) ? 'ground' : "
        "           (isPowerNetName(padNet) ? 'power' : 'signal')); "
        "      } "
        "    } "
        "const schematics = await "
        "eda.dmt_Schematic.getAllSchematicsInfo(); "
        "const schematic = schematics.find("
        "s => s.name === identity.schematicName); "
        "const page = schematic && schematic.page.find("
        "p => p.name === identity.pageName); "
        "if (page) { "
        "  const tabId = await "
        "    eda.dmt_EditorControl.openDocument(page.uuid); "
        "  if (tabId) await "
        "    eda.dmt_EditorControl.waitForDocumentReady(tabId); "
        "} "
        "return { pcb, pcbTotal, pcbIndex: identity.pcbIndex, "
        "  ready, viaCount: vias.length, "
        "  analyzedPairs, skippedBlindPairs, findings, "
        "  pourCount, pouredCount, unmappedPouredCount, "
        "  pouredGridFillCount, primitiveFillCount, "
        "  primitiveFillUnsupportedCount, "
        "  planeGeometrySkipped, "
        "  planeFindings: Object.values(planeMap), "
        "  boardEdgeFindings: Object.values(edgeMap), "
        "  boardOutlineCount, invalidBoardOutlineCount, "
        "  boardEdgeCheckSkipped: "
        "    !boardEdgeEligible, boardEdgeSkipReason, trackCount, "
        "  arcCount, padCount, unsupportedPadCount, "
        "  pouredCopperSurfaceCount: edgeCopperSurfaces.length, "
        "  pouredEdgeCheckSkipped, "
        "  dfmFindings: Object.values(dfmMap), "
        "  thinTraceCount, powerTraceTooNarrowCount, "
        "  pcbDecouplingTooFarCount, viaInPadCount, "
        "  blindViaCount, diffPairDiagnostics, "
        "  pcbOrphanComponents, "
        "  highLowVoltageCandidates, "
        "  highLowVoltageUnsupportedObjects };";

    std::size_t pcb_diagnostic_count = 0;
    json pcb_report = {
        {"available", false},
        {"viaCount", 0},
        {"pcbIndex", args.pcb_index},
        {"pcbTotal", 0},
        {"requiredClearanceMm", via_clearance_mm},
        {"layerAware", false},
        {"analyzedViaPairs", 0},
        {"skippedBlindViaPairs", 0},
        {"pourCount", 0},
        {"pouredCount", 0},
        {"unmappedPouredCount", 0},
        {"pouredGridFillCount", 0},
        {"primitiveFillCount", 0},
        {"primitiveFillUnsupportedCount", 0},
        {"planeGeometrySkipped", 0},
        {"diffPairDiagnostics", 0},
        {"planeDiagnostics", 0},
        {"boardEdgeClearanceMm", via_clearance_mm},
        {"boardOutlineCount", 0},
        {"invalidBoardOutlineCount", 0},
        {"boardEdgeCheckSkipped", false},
        {"boardEdgeSkipReason", ""},
        {"trackCount", 0},
        {"arcCount", 0},
        {"padCount", 0},
        {"unsupportedPadCount", 0},
        {"pouredCopperSurfaceCount", 0},
        {"pouredEdgeCheckSkipped", 0},
        {"dfmDiagnostics", 0},
        {"thinTraceCount", 0},
        {"powerTraceTooNarrowCount", 0},
        {"pcbDecouplingTooFarCount", 0},
        {"blindViaCount", 0},
        {"crossStageDiagnostics", 0},
        {"pcbOrphanComponents", json::array()},
        {"viaInPadCount", 0},
        {"dfmCostImpact", "requires_quote"},
        {"boardEdgeDiagnostics", 0},
        {"highLowVoltageEnabled",
         safety_clearance_config.enabled},
        {"highLowVoltageCheckPerformed", false},
        {"highLowVoltageClearanceMm",
         safety_clearance_config.clearance_mm},
        {"highLowVoltageLayerMode",
         eda_fixer::high_low_voltage_layer_mode_name(
             safety_clearance_config.layer_mode)},
        {"highLowVoltageLayerAware",
         safety_clearance_config.layer_mode ==
             eda_fixer::HighLowVoltageLayerMode::SameLayer},
        {"highLowVoltageLayerSkippedPairs", 0},
        {"highLowVoltageDiagnostics", 0},
        {"highLowVoltageGroupCount", 0},
        {"highLowVoltageViolatingPairs", 0},
        {"highLowVoltageOverlappingPairs", 0},
        {"highLowVoltageCandidateCount", 0},
        {"highLowVoltageHighObjects", 0},
        {"highLowVoltageLowObjects", 0},
        {"highLowVoltageAnalyzedPairs", 0},
        {"highLowVoltageExcludedObjects", 0},
        {"highLowVoltageUnsupportedObjects", 0},
        {"highLowVoltagePourCheck",
         safety_clearance_config.enabled
             ? "pending" : "disabled"},
        {"highLowVoltagePrimitiveFillCheck",
         safety_clearance_config.enabled
             ? "pending" : "disabled"},
        {"highLowVoltagePourSkipReason", ""},
        {"diagnostics", 0},
    };

    json plane_findings = json::array();
    json board_edge_findings = json::array();
    json dfm_findings = json::array();
    json orphan_findings = json::array();
    std::size_t cross_stage_diagnostic_count = 0;
    std::size_t dfm_diagnostic_count = 0;
    std::size_t diff_pair_diagnostic_count = 0;
    std::size_t board_edge_diagnostic_count = 0;
    std::size_t plane_diagnostic_count = 0;
    std::size_t high_low_diagnostic_count = 0;
    const auto pcb_response = cli.invoke(pcb_code);
    if (pcb_response.ok &&
        pcb_response.body.contains("value") &&
        pcb_response.body["value"].is_object()) {
        const json& data = pcb_response.body["value"];
        const json findings =
            data.value("findings", json::array());
        plane_findings =
            data.value("planeFindings", json::array());
        board_edge_findings =
            data.value("boardEdgeFindings", json::array());
        dfm_findings =
            data.value("dfmFindings", json::array());
        pcb_report["thinTraceCount"] =
            data.value("thinTraceCount", 0);
        pcb_report["powerTraceTooNarrowCount"] =
            data.value("powerTraceTooNarrowCount", 0);
        pcb_report["pcbDecouplingTooFarCount"] =
            data.value("pcbDecouplingTooFarCount", 0);
        pcb_report["blindViaCount"] =
            data.value("blindViaCount", 0);
        orphan_findings =
            data.value("pcbOrphanComponents", json::array());
        pcb_report["pcbOrphanComponents"] = orphan_findings;
        pcb_report["viaInPadCount"] =
            data.value("viaInPadCount", 0);
        const json high_low_candidates =
            data.value(
                "highLowVoltageCandidates", json::array());
        pcb_report["highLowVoltageCandidateCount"] =
            high_low_candidates.size();
        pcb_report["highLowVoltageUnsupportedObjects"] =
            data.value(
                "highLowVoltageUnsupportedObjects", 0);

        pcb_report["available"] = true;
        pcb_report["ready"] = data.value("ready", false);
        pcb_report["pcbTotal"] =
            data.value("pcbTotal", 0);
        pcb_report["pcbIndex"] =
            data.value("pcbIndex", args.pcb_index);
        pcb_report["viaCount"] = data.value("viaCount", 0);
        pcb_report["analyzedViaPairs"] =
            data.value("analyzedPairs", 0);
        pcb_report["skippedBlindViaPairs"] =
            data.value("skippedBlindPairs", 0);
        pcb_report["pourCount"] =
            data.value("pourCount", 0);
        pcb_report["pouredCount"] =
            data.value("pouredCount", 0);
        pcb_report["unmappedPouredCount"] =
            data.value("unmappedPouredCount", 0);
        pcb_report["pouredGridFillCount"] =
            data.value("pouredGridFillCount", 0);
        pcb_report["primitiveFillCount"] =
            data.value("primitiveFillCount", 0);
        pcb_report["primitiveFillUnsupportedCount"] =
            data.value(
                "primitiveFillUnsupportedCount", 0);
        pcb_report["planeGeometrySkipped"] =
            data.value("planeGeometrySkipped", 0);
        pcb_report["diffPairDiagnostics"] =
            data.value("diffPairDiagnostics", 0);
        pcb_report["boardOutlineCount"] =
            data.value("boardOutlineCount", 0);
        pcb_report["invalidBoardOutlineCount"] =
            data.value("invalidBoardOutlineCount", 0);
        pcb_report["boardEdgeCheckSkipped"] =
            data.value("boardEdgeCheckSkipped", false);
        pcb_report["boardEdgeSkipReason"] =
            data.value("boardEdgeSkipReason", std::string{});
        pcb_report["trackCount"] =
            data.value("trackCount", 0);
        pcb_report["arcCount"] =
            data.value("arcCount", 0);
        pcb_report["padCount"] =
            data.value("padCount", 0);
        pcb_report["unsupportedPadCount"] =
            data.value("unsupportedPadCount", 0);
        pcb_report["pouredCopperSurfaceCount"] =
            data.value("pouredCopperSurfaceCount", 0);
        pcb_report["pouredEdgeCheckSkipped"] =
            data.value("pouredEdgeCheckSkipped", 0);
        pcb_report["highLowVoltageCheckPerformed"] =
            safety_clearance_config.enabled &&
            data.value("ready", false);
        if (safety_clearance_config.enabled &&
            data.value("ready", false)) {
            pcb_report["highLowVoltagePourCheck"] =
                "included";
            pcb_report["highLowVoltagePrimitiveFillCheck"] =
                "included";
            if (data.value("unmappedPouredCount", 0) > 0) {
                pcb_report["highLowVoltagePourSkipReason"] =
                    "Internal plane pours without a pour "
                    "primitive mapping are skipped.";
            }
        }

        if (data.contains("pcb") && data["pcb"].is_object()) {
            pcb_report["pcbName"] =
                data["pcb"].value("name", std::string{});
            pcb_report["pcbUuid"] =
                data["pcb"].value("uuid", std::string{});
        }

        for (const json& finding : findings) {
            const json& a = finding["viaA"];
            const json& b = finding["viaB"];
            const std::string net_a =
                semantic_string(a, "net");
            const std::string net_b =
                semantic_string(b, "net");
            const std::string pair =
                net_a < net_b ? net_a + "|" + net_b
                              : net_b + "|" + net_a;

            json item = issue(
                "VIA_CLEARANCE_CONFLICT", "error",
                "Different-net vias are closer than the required "
                "copper clearance", {});
            item["source"] = "pcb";
            item["fingerprint"] =
                semantic_fingerprint(
                    "VIA_CLEARANCE_CONFLICT", pair,
                    {semantic_string(a, "primitiveId"),
                     semantic_string(b, "primitiveId")});
            item["evidence"] = {
                {"viaA", a},
                {"viaB", b},
                {"centerDistanceMm",
                 finding.value("centerDistanceMm", 0.0)},
                {"copperEdgeGapMm",
                 finding.value("copperEdgeGapMm", 0.0)},
                {"requiredClearanceMm", via_clearance_mm},
                {"coordinateUnit", "mil"},
                {"layerAware", false},
            };
            item["confidence"] = "high";
            item["recommendation"] =
                "Review via placement and layer usage manually; "
                "do not move PCB objects automatically";
            issues.push_back(std::move(item));
            ++pcb_diagnostic_count;
        }

        if (safety_clearance_config.enabled &&
            data.value("ready", false)) {
            std::vector<eda_fixer::ClearanceCopperObject>
                clearance_objects;
            clearance_objects.reserve(
                high_low_candidates.size());
            for (const json& candidate :
                 high_low_candidates) {
                if (!candidate.is_object()) {
                    continue;
                }
                clearance_objects.push_back(
                    clearance_object_from_json(candidate));
            }
            const auto safety =
                eda_fixer::evaluate_high_low_voltage_clearance(
                    safety_clearance_config,
                    clearance_objects);
            pcb_report["highLowVoltageHighObjects"] =
                safety.high_object_count;
            pcb_report["highLowVoltageLowObjects"] =
                safety.low_object_count;
            pcb_report["highLowVoltageAnalyzedPairs"] =
                safety.analyzed_pairs;
            pcb_report["highLowVoltageLayerSkippedPairs"] =
                safety.layer_skipped_pairs;
            pcb_report["highLowVoltageExcludedObjects"] =
                safety.excluded_object_count;
            const std::size_t unsupported =
                pcb_report
                    .value(
                        "highLowVoltageUnsupportedObjects",
                        std::size_t{0}) +
                safety.unsupported_object_count;
            pcb_report["highLowVoltageUnsupportedObjects"] =
                unsupported;

            constexpr std::size_t kMaxWorstFindings = 10;
            const auto safety_groups =
                eda_fixer::group_high_low_voltage_findings(
                    safety.findings, kMaxWorstFindings);
            std::size_t overlap_pair_count = 0;
            for (const auto& group : safety_groups) {
                overlap_pair_count += group.overlap_count;
            }
            pcb_report["highLowVoltageGroupCount"] =
                safety_groups.size();
            pcb_report["highLowVoltageViolatingPairs"] =
                safety.findings.size();
            pcb_report["highLowVoltageOverlappingPairs"] =
                overlap_pair_count;

            for (const auto& group : safety_groups) {
                if (group.worst_findings.empty()) {
                    continue;
                }
                const std::string high_net =
                    group.high_net;
                const std::string low_net =
                    group.low_net;
                const std::string net_pair =
                    high_net < low_net
                        ? high_net + "|" + low_net
                        : low_net + "|" + high_net;
                std::set<std::string> primitive_ids;
                json worst_pairs = json::array();
                for (const auto& finding :
                     group.worst_findings) {
                    if (!finding.high.primitive_id.empty()) {
                        primitive_ids.insert(
                            finding.high.primitive_id);
                    }
                    if (!finding.low.primitive_id.empty()) {
                        primitive_ids.insert(
                            finding.low.primitive_id);
                    }
                    worst_pairs.push_back(
                        clearance_pair_evidence(finding));
                }
                const auto& worst =
                    group.worst_findings.front();
                json item = issue(
                    "HIGH_LOW_VOLTAGE_CLEARANCE",
                    "error",
                    "强电与弱电安全间距不足，禁止打样",
                    std::vector<std::string>(
                        primitive_ids.begin(),
                        primitive_ids.end()));
                item["source"] = "pcb";
                item["category"] = "safety";
                item["fingerprint"] =
                    semantic_fingerprint(
                        "HIGH_LOW_VOLTAGE_CLEARANCE",
                        net_pair, {});
                item["evidence"] = {
                    {"highVoltageNet", high_net},
                    {"lowVoltageNet", low_net},
                    {"highVoltageObject",
                     clearance_object_evidence(
                         worst.high)},
                    {"lowVoltageObject",
                     clearance_object_evidence(
                         worst.low)},
                    {"copperEdgeGapMm",
                     worst.measurement.edge_gap_mm},
                    {"requiredClearanceMm",
                     safety_clearance_config.clearance_mm},
                    {"copperOverlap",
                     worst.measurement.overlap},
                    {"violationCount",
                     group.violation_count},
                    {"overlappingPairCount",
                     group.overlap_count},
                    {"reportedPairCount",
                     group.worst_findings.size()},
                    {"omittedPairCount",
                     group.violation_count -
                         group.worst_findings.size()},
                    {"measurementQuality",
                     worst.measurement
                         .measurement_quality},
                    {"geometryQualityA",
                     worst.measurement
                         .geometry_quality_a},
                    {"geometryQualityB",
                     worst.measurement
                         .geometry_quality_b},
                    {"layerAware",
                     safety_clearance_config.layer_mode ==
                         eda_fixer::HighLowVoltageLayerMode::
                             SameLayer},
                    {"layerMode",
                     eda_fixer::high_low_voltage_layer_mode_name(
                         safety_clearance_config.layer_mode)},
                    {"clearanceType",
                     safety_clearance_config.layer_mode ==
                             eda_fixer::HighLowVoltageLayerMode::
                                 SameLayer
                         ? "2d-same-layer-copper-edge-clearance"
                         : "2d-projected-copper-edge-clearance"},
                    {"prototypeAllowed", false},
                    {"coordinateUnit", "mil"},
                    {"scopeNote",
                     "Two-dimensional copper clearance, not "
                     "certified creepage or clearance."},
                    {"worstObjectPairs", worst_pairs},
                };
                const std::string quality =
                    worst.measurement.measurement_quality;
                item["confidence"] =
                    quality == "exact-2d-copper-edge"
                        ? "high"
                        : (quality.find("assumed") !=
                                   std::string::npos
                               ? "low"
                               : "medium");
                item["prototypeBlocked"] = true;
                item["manualReviewRequired"] = true;
                item["recommendation"] =
                    "强电与弱电安全间距不足，禁止打样。"
                    "共检出 " +
                    std::to_string(group.violation_count) +
                    " 处对象对，请先增大铜边间距或确认隔离边界后重新检测";
                issues.push_back(std::move(item));
                ++pcb_diagnostic_count;
                ++high_low_diagnostic_count;
            }
        }
    } else {
        pcb_report["error"] =
            pcb_response.error.empty()
                ? std::string("PCB query failed")
                : pcb_response.error;
        if (pcb_response.body.is_object() &&
            pcb_response.body.contains("error")) {
            pcb_report["errorDetail"] =
                pcb_response.body["error"];
        }
        if (!pcb_response.raw.empty()) {
            const std::size_t keep = 2000;
            pcb_report["rawTail"] =
                pcb_response.raw.size() > keep
                    ? pcb_response.raw.substr(
                          pcb_response.raw.size() - keep)
                    : pcb_response.raw;
        }
    }
    for (const json& finding : plane_findings) {
        if (!finding.contains("via") || !finding["via"].is_object()) {
            continue;
        }
        const json& via = finding["via"];
        const std::string via_id =
            semantic_string(via, "primitiveId");
        const std::string via_net =
            semantic_string(via, "net");
        const std::string pour_net =
            semantic_string(finding, "pourNet");
        const std::string pour_id =
            semantic_string(finding, "pourId");

        json item = issue(
            "VIA_PLANE_CLEARANCE_CONFLICT", "error",
            "Different-net via is too close to an actual copper plane",
            {});
        item["source"] = "pcb";
        item["fingerprint"] =
            semantic_fingerprint(
                "VIA_PLANE_CLEARANCE_CONFLICT",
                via_net + "|" + pour_net,
                {via_id, pour_id});
        item["evidence"] = {
            {"via", via},
            {"pourNet", pour_net},
            {"pourPrimitiveId", pour_id},
            {"pouredPrimitiveId",
             semantic_string(finding, "pouredId")},
            {"fillId", semantic_string(finding, "fillId")},
            {"layer", finding.value("layer", 0)},
            {"viaCenterInsideCopper",
             finding.value("inside", false)},
            {"boundaryDistanceMm",
             finding.value("boundaryDistanceMm", 0.0)},
            {"copperEdgeGapMm",
             finding.value("copperEdgeGapMm", 0.0)},
            {"requiredClearanceMm", via_clearance_mm},
            {"coordinateUnit", "mil"},
        };
        item["confidence"] = "high";
        item["recommendation"] =
            "Review plane clearance manually; do not move PCB objects "
            "automatically";
        issues.push_back(std::move(item));
        ++pcb_diagnostic_count;
        ++plane_diagnostic_count;
    }
    pcb_report["planeDiagnostics"] = plane_diagnostic_count;

    for (const json& finding : board_edge_findings) {
        const std::string kind =
            semantic_string(finding, "kind");
        const std::string primitive_id =
            semantic_string(finding, "primitiveId");
        const std::string quality =
            semantic_string(finding, "measurementQuality");

        json item = issue(
            "COPPER_BOARD_EDGE_CLEARANCE", "warning",
            kind + " copper is too close to the board outline", {});
        item["source"] = "pcb";
        item["fingerprint"] =
            semantic_fingerprint(
                "COPPER_BOARD_EDGE_CLEARANCE",
                semantic_string(finding, "net"), {primitive_id});
        item["evidence"] = finding;
        item["confidence"] =
            quality == "conservative-pad-bounds" ? "medium" : "high";
        item["recommendation"] =
            "Review copper-to-board-edge clearance manually; "
            "do not move PCB objects automatically";
        issues.push_back(std::move(item));
        ++pcb_diagnostic_count;
        ++board_edge_diagnostic_count;
    }
    pcb_report["boardEdgeDiagnostics"] =
        board_edge_diagnostic_count;

    for (const json& finding : dfm_findings) {
        const std::string kind =
            semantic_string(finding, "kind");
        std::string code = "DFM_THIN_TRACE";
        std::string message =
            "Track width is below 0.15mm and may require a "
            "high-precision process";
        if (kind == "ViaInPad") {
            code = "DFM_VIA_IN_PAD";
            message =
                "Via is placed inside pad copper, which may require "
                "special PCB process and higher cost";
        } else if (kind == "PowerTraceTooNarrow") {
            code = "POWER_TRACE_TOO_NARROW";
            message =
                "Power trace width is below 0.2mm and may cause "
                "voltage drop or excessive heating";
        } else if (kind == "PcbDecouplingTooFar") {
            code = "PCB_DECOUPLING_TOO_FAR";
            message =
                "Decoupling capacitor is farther than the configured "
                "distance from the powered component";
        } else if (kind == "BlindVia") {
            code = "DFM_BLIND_VIA";
            message =
                "Blind or buried via requires additional layer and "
                "manufacturing processes";
        } else if (kind == "DiffPairLengthMismatch") {
            code = "DIFF_PAIR_LENGTH_MISMATCH";
            message =
                "Differential-pair track lengths differ by more than "
                "the configured skew threshold";
        }
        const std::string primitive_id =
            semantic_string(
                finding,
                kind == "ViaInPad" ? "padId" : "primitiveId");

        json item = issue(code, "warning", message, {});
        if (kind == "ViaInPad") {
            item["net"] =
                semantic_string(finding, "padNet");
        }
        item["source"] = "pcb-dfm";
        item["fingerprint"] =
            semantic_fingerprint(
                code,
                semantic_string(finding, "net"), {primitive_id});
        item["evidence"] = finding;
        item["confidence"] =
            kind == "ViaInPad" ? "medium" : "high";
        if (kind == "ViaInPad") {
            annotate_via_in_pad_intent(item, finding);
        } else if (kind == "PcbDecouplingTooFar") {
            annotate_decoupling_placement_intent(item, finding);
        } else if (kind == "DiffPairLengthMismatch") {
            const auto intent =
                eda_fixer::infer_diff_pair_intent(
                    semantic_string(finding, "netA"),
                    semantic_string(finding, "netB"));
            item["category"] = "signal-integrity";
            item["interfaceType"] = intent.interface_type;
            item["interfaceConfidence"] = intent.confidence;
            item["reviewFocus"] = intent.review_focus;
            item["alternativeInterfaces"] = intent.alternatives;
            item["inferredIntent"] = intent.inferred_intent;
            item["intentConfidence"] = intent.confidence;
            item["intentEvidence"] = {
                {"netA", semantic_string(finding, "netA")},
                {"netB", semantic_string(finding, "netB")},
                {"skewMil", finding.value("skewMil", 0.0)},
                {"requiredSkewMil",
                 finding.value("requiredSkewMil", 0.0)},
                {"measurementQuality",
                 semantic_string(finding, "measurementQuality")},
            };
            item["manualReviewRequired"] = true;
        }
        item["costImpact"] = "requires_quote";
        item["recommendation"] =
            kind == "ViaInPad"
                ? "Review whether via-in-pad is required; confirm "
                  "resin plug or via filling capability with the PCB "
                  "manufacturer"
                : "Consider increasing the trace width unless impedance, "
                  "density, or package constraints require the thin trace";
        issues.push_back(std::move(item));
        ++pcb_diagnostic_count;
        ++dfm_diagnostic_count;
        if (code == "DIFF_PAIR_LENGTH_MISMATCH") {
            ++diff_pair_diagnostic_count;
        }
    }
    pcb_report["dfmDiagnostics"] = dfm_diagnostic_count;

    for (const json& finding : orphan_findings) {
        const std::string designator =
            semantic_string(finding, "designator");
        json item = issue(
            "PCB_ORPHAN_COMPONENT", "warning",
            "PCB contains a footprint that is not present in the "
            "schematic designator set", {});
        item["source"] = "pcb-cross-stage";
        item["designator"] = designator;
        item["fingerprint"] =
            semantic_fingerprint(
                "PCB_ORPHAN_COMPONENT", "", {designator});
        item["evidence"] = finding;
        item["confidence"] = "high";
        annotate_orphan_intent(item, finding);
        item["recommendation"] =
            "Review the inferred intent, evidence, and alternatives; "
            "confirm whether this is a schematic/PCB mismatch or an "
            "intentional board variant";
        issues.push_back(std::move(item));
        ++pcb_diagnostic_count;
        ++cross_stage_diagnostic_count;
    }
    pcb_report["crossStageDiagnostics"] =
        cross_stage_diagnostic_count;

    pcb_report["diffPairDiagnostics"] =
        diff_pair_diagnostic_count;
    pcb_report["diagnostics"] = pcb_diagnostic_count;

    json ignored_by_rule_config = json::array();
    if (!issues.empty()) {
        const auto filtered = eda_fixer::filter_ignored_issues(
            issues, rules_config, ignored_by_rule_config);
        for (const json& ignored_item : ignored_by_rule_config) {
            const std::string source =
                ignored_item.value("source", std::string{});
            if (source == "pcb" || source == "pcb-dfm" ||
                source == "pcb-cross-stage") {
                if (pcb_diagnostic_count > 0) --pcb_diagnostic_count;
                if (ignored_item.value(
                        "code", std::string{}) ==
                        "HIGH_LOW_VOLTAGE_CLEARANCE" &&
                    high_low_diagnostic_count > 0) {
                    --high_low_diagnostic_count;
                }
            } else if (design_diagnostic_count > 0) {
                --design_diagnostic_count;
            }
        }
        issues = filtered;
        pcb_report["diagnostics"] = pcb_diagnostic_count;
        if (design_report.is_object()) {
            design_report["diagnostics"] = design_diagnostic_count;
        }
    }
    pcb_report["highLowVoltageDiagnostics"] =
        high_low_diagnostic_count;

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
                          {"pcbDiagnostics", pcb_diagnostic_count},
                          {"designDiagnostics",
                           design_diagnostic_count},
                      }},
                     {"issues", issues},
                     {"components", components},
                     {"drc", drc_report},
                     {"design", design_report},
                    {"ignoredDiagnostics", ignored_diagnostics},
                    {"pcb", pcb_report},
                     {"rules",
                      {
                          {"source", rules_file},
                          {"ignore",
                           rules_config.value(
                               "ignore", json::array())},
                          {"highLowVoltage",
                           eda_fixer::high_low_voltage_config_json(
                               safety_clearance_config)},
                      }},
                    {"ignoredByRuleConfig", ignored_by_rule_config},
                                 }).dump(2)
              << '\n';

    return 0;
}
