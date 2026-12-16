#pragma once

#include <cstddef>
#include <string>
#include <vector>

#include "json.hpp"

namespace eda_fixer {

enum class HighLowVoltageLayerMode {
    Projected,
    SameLayer,
};

struct HighLowVoltageConfig {
    bool enabled = true;
    double clearance_mm = 2.54;
    HighLowVoltageLayerMode layer_mode =
        HighLowVoltageLayerMode::Projected;
    std::vector<std::string> high_voltage_net_patterns = {
        "*220V*", "AC_L*", "AC_N*", "L_IN*", "*_L_IN",
        "HV*", "*_HV", "*HIGH_VOLTAGE*",
    };
    std::vector<std::string> low_voltage_net_patterns = {
        "3V3", "+3V3", "*_3V3", "3.3V", "+3.3V", "*_3.3V",
        "5V", "+5V", "*_5V", "VCC*", "VDD*", "*GND*",
        "SDA*", "*_SDA", "SCL*", "*_SCL",
        "TX*", "*_TX", "RX*", "*_RX",
    };
    std::vector<std::string> excluded_designator_patterns;
    std::vector<std::string> excluded_component_patterns;
};

enum class VoltageDomain {
    None,
    High,
    Low,
};

struct ClearancePoint {
    double x_mil = 0.0;
    double y_mil = 0.0;
};

struct ClearanceCopperObject {
    std::string kind;  // Track, Arc, Via, Pad, Pour, Fill
    std::string primitive_id;
    std::string net;
    std::string layer;
    std::string designator;
    std::string component_name;
    std::string pad_number;
    std::string pad_shape;
    double x_mil = 0.0;
    double y_mil = 0.0;
    double x2_mil = 0.0;
    double y2_mil = 0.0;
    double width_mil = 0.0;
    double height_mil = 0.0;
    double rotation_deg = 0.0;
    double pad_corner_round = 0.0;
    int pad_sides = 0;
    double arc_angle_deg = 0.0;
    std::string pour_id;
    std::vector<std::vector<ClearancePoint>> pour_rings;
    std::vector<std::vector<ClearancePoint>> stroke_paths;
    double stroke_width_mil = 0.0;
    std::string geometry_quality;
};

struct ClearanceMeasurement {
    double edge_gap_mm = 0.0;
    bool overlap = false;
    std::string measurement_quality;
    std::string geometry_quality_a;
    std::string geometry_quality_b;
};

struct HighLowVoltageFinding {
    ClearanceCopperObject high;
    ClearanceCopperObject low;
    ClearanceMeasurement measurement;
};

struct HighLowVoltageEvaluation {
    std::vector<HighLowVoltageFinding> findings;
    std::size_t high_object_count = 0;
    std::size_t low_object_count = 0;
    std::size_t analyzed_pairs = 0;
    std::size_t layer_skipped_pairs = 0;
    std::size_t excluded_object_count = 0;
    std::size_t unsupported_object_count = 0;
};

struct HighLowVoltageGroup {
    std::string high_net;
    std::string low_net;
    std::size_t violation_count = 0;
    std::size_t overlap_count = 0;
    ClearanceMeasurement worst_measurement;
    std::vector<HighLowVoltageFinding> worst_findings;
};

HighLowVoltageConfig parse_high_low_voltage_config(
    const nlohmann::json& rules_config);

nlohmann::json high_low_voltage_config_json(
    const HighLowVoltageConfig& config);

std::string high_low_voltage_layer_mode_name(
    HighLowVoltageLayerMode mode);

bool clearance_objects_share_layer(
    const HighLowVoltageConfig& config,
    const ClearanceCopperObject& a,
    const ClearanceCopperObject& b);

bool wildcard_match_ci(const std::string& pattern,
                       const std::string& value);

VoltageDomain classify_voltage_domain(
    const HighLowVoltageConfig& config,
    const std::string& net);

bool clearance_object_excluded(
    const HighLowVoltageConfig& config,
    const ClearanceCopperObject& object);

ClearanceMeasurement measure_copper_clearance(
    const ClearanceCopperObject& a,
    const ClearanceCopperObject& b);

HighLowVoltageEvaluation evaluate_high_low_voltage_clearance(
    const HighLowVoltageConfig& config,
    const std::vector<ClearanceCopperObject>& objects);

std::vector<HighLowVoltageGroup>
group_high_low_voltage_findings(
    const std::vector<HighLowVoltageFinding>& findings,
    std::size_t max_findings_per_group = 10);

}  // namespace eda_fixer
