#include <cmath>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"
#include "safety_clearance.hpp"

using json = nlohmann::json;
using eda_fixer::ClearanceCopperObject;
using eda_fixer::HighLowVoltageConfig;
using eda_fixer::HighLowVoltageFinding;
using eda_fixer::HighLowVoltageLayerMode;
using eda_fixer::VoltageDomain;

namespace {

bool nearly_equal(double left, double right,
                  double tolerance = 1e-6) {
    return std::abs(left - right) <= tolerance;
}

ClearanceCopperObject track(
    const std::string& id, const std::string& net,
    double start_x, double start_y,
    double end_x, double end_y, double width) {
    ClearanceCopperObject object;
    object.kind = "Track";
    object.primitive_id = id;
    object.net = net;
    object.layer = "1";
    object.x_mil = start_x;
    object.y_mil = start_y;
    object.x2_mil = end_x;
    object.y2_mil = end_y;
    object.width_mil = width;
    object.height_mil = width;
    return object;
}

ClearanceCopperObject via(
    const std::string& id, const std::string& net,
    double x, double y, double diameter) {
    ClearanceCopperObject object;
    object.kind = "Via";
    object.primitive_id = id;
    object.net = net;
    object.layer = "multi-layer";
    object.x_mil = x;
    object.y_mil = y;
    object.width_mil = diameter;
    object.height_mil = diameter;
    return object;
}

ClearanceCopperObject arc(
    const std::string& id, const std::string& net,
    double start_x, double start_y,
    double end_x, double end_y,
    double angle_deg, double width,
    const std::string& layer = "1") {
    ClearanceCopperObject object;
    object.kind = "Arc";
    object.primitive_id = id;
    object.net = net;
    object.layer = layer;
    object.x_mil = start_x;
    object.y_mil = start_y;
    object.x2_mil = end_x;
    object.y2_mil = end_y;
    object.width_mil = width;
    object.height_mil = width;
    object.arc_angle_deg = angle_deg;
    return object;
}

ClearanceCopperObject pad(
    const std::string& id, const std::string& net,
    const std::string& shape, double x, double y,
    double width, double height, double rotation_deg = 0.0,
    const std::string& designator = {},
    const std::string& component_name = {},
    double corner_round = 0.0,
    int sides = 0) {
    ClearanceCopperObject object;
    object.kind = "Pad";
    object.primitive_id = id;
    object.net = net;
    object.layer = "1";
    object.designator = designator;
    object.component_name = component_name;
    object.pad_number = "1";
    object.pad_shape = shape;
    object.x_mil = x;
    object.y_mil = y;
    object.width_mil = width;
    object.height_mil = height;
    object.rotation_deg = rotation_deg;
    object.pad_corner_round = corner_round;
    object.pad_sides = sides;
    return object;
}

ClearanceCopperObject pour(
    const std::string& id, const std::string& net,
    const std::string& layer,
    const std::vector<std::vector<std::pair<double, double>>>& rings) {
    ClearanceCopperObject object;
    object.kind = "Pour";
    object.primitive_id = id;
    object.pour_id = "border-" + id;
    object.net = net;
    object.layer = layer;
    for (const auto& source_ring : rings) {
        std::vector<eda_fixer::ClearancePoint> ring;
        for (const auto& point : source_ring) {
            ring.push_back({point.first, point.second});
        }
        object.pour_rings.push_back(std::move(ring));
    }
    return object;
}

int fail(const std::string& message) {
    std::cerr << message << '\n';
    return 1;
}

HighLowVoltageFinding safety_finding(
    const std::string& high_net,
    const std::string& low_net,
    const std::string& high_id,
    const std::string& low_id,
    double edge_gap_mm,
    bool overlap = false) {
    HighLowVoltageFinding finding;
    finding.high.kind = "Track";
    finding.high.primitive_id = high_id;
    finding.high.net = high_net;
    finding.low.kind = "Track";
    finding.low.primitive_id = low_id;
    finding.low.net = low_net;
    finding.measurement.edge_gap_mm = edge_gap_mm;
    finding.measurement.overlap = overlap;
    finding.measurement.measurement_quality =
        "exact-2d-copper-edge";
    finding.measurement.geometry_quality_a =
        "exact-track-capsule";
    finding.measurement.geometry_quality_b =
        "exact-track-capsule";
    return finding;
}

}  // namespace

int main() {
    HighLowVoltageConfig defaults;
    if (!defaults.enabled ||
        !nearly_equal(defaults.clearance_mm, 2.54)) {
        return fail("unexpected safety defaults");
    }
    if (eda_fixer::classify_voltage_domain(
            defaults, "220V_L") != VoltageDomain::High ||
        eda_fixer::classify_voltage_domain(
            defaults, "AC_N") != VoltageDomain::High ||
        eda_fixer::classify_voltage_domain(
            defaults, "HV_GND") != VoltageDomain::High ||
        eda_fixer::classify_voltage_domain(
            defaults, "3V3") != VoltageDomain::Low ||
        eda_fixer::classify_voltage_domain(
            defaults, "+5V") != VoltageDomain::Low ||
        eda_fixer::classify_voltage_domain(
            defaults, "SDA") != VoltageDomain::Low ||
        eda_fixer::classify_voltage_domain(
            defaults, "25V") != VoltageDomain::None) {
        return fail("network classification mismatch");
    }
    if (!eda_fixer::wildcard_match_ci("hv*", "HVDC") ||
        eda_fixer::wildcard_match_ci("5V", "25V")) {
        return fail("wildcard matching mismatch");
    }

    const json custom_rules = {
        {"highLowVoltage",
         {
             {"enabled", true},
             {"clearanceMm", 1.2},
             {"layerMode", "same-layer"},
             {"highVoltageNetPatterns", {"PRI*"}},
             {"lowVoltageNetPatterns", {"SEC*"}},
             {"excludedDesignatorPatterns", {"OK*"}},
             {"excludedComponentPatterns", {"*transformer*"}},
         }},
    };
    const HighLowVoltageConfig custom =
        eda_fixer::parse_high_low_voltage_config(custom_rules);
    if (!nearly_equal(custom.clearance_mm, 1.2) ||
        custom.layer_mode !=
            HighLowVoltageLayerMode::SameLayer ||
        eda_fixer::classify_voltage_domain(
            custom, "PRI_L") != VoltageDomain::High ||
        eda_fixer::classify_voltage_domain(
            custom, "SEC_5V") != VoltageDomain::Low) {
        return fail("custom safety configuration mismatch");
    }
    const json effective =
        eda_fixer::high_low_voltage_config_json(custom);
    if (!effective["enabled"].get<bool>() ||
        !nearly_equal(
            effective["clearanceMm"].get<double>(), 1.2) ||
        effective["layerMode"] != "same-layer" ||
        effective["highVoltageNetPatterns"] !=
            json::array({"PRI*"}) ||
        effective["excludedComponentPatterns"] !=
            json::array({"*transformer*"})) {
        return fail("effective safety configuration echo mismatch");
    }
    bool rejected = false;
    try {
        eda_fixer::parse_high_low_voltage_config({
            {"highLowVoltage", {{"clearanceMm", 0.0}}},
        });
    } catch (const std::runtime_error&) {
        rejected = true;
    }
    if (!rejected) {
        return fail("invalid clearance threshold was accepted");
    }
    rejected = false;
    try {
        eda_fixer::parse_high_low_voltage_config({
            {"highLowVoltage", {{"layerMode", "unknown"}}},
        });
    } catch (const std::runtime_error&) {
        rejected = true;
    }
    if (!rejected) {
        return fail("invalid layer mode was accepted");
    }
    rejected = false;
    try {
        eda_fixer::parse_high_low_voltage_config({
            {"highLowVoltage", {{"clearanceMmm", 2.54}}},
        });
    } catch (const std::runtime_error&) {
        rejected = true;
    }
    if (!rejected) {
        return fail("unknown safety key was accepted");
    }

    const double one_mm_mil = 1.0 / 0.0254;
    const double edge_offsets = 10.0 + one_mm_mil;
    const ClearanceCopperObject high_track =
        track("h1", "220V", 0.0, 0.0, 1000.0, 0.0, 10.0);
    const ClearanceCopperObject low_track =
        track("l1", "3V3", 0.0, edge_offsets,
              1000.0, edge_offsets, 10.0);
    const auto one_mm =
        eda_fixer::measure_copper_clearance(
            high_track, low_track);
    if (!nearly_equal(one_mm.edge_gap_mm, 1.0) ||
        one_mm.overlap ||
        one_mm.measurement_quality != "exact-2d-copper-edge") {
        return fail("parallel track clearance mismatch");
    }

    auto evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            defaults, {high_track, low_track});
    if (evaluation.findings.size() != 1 ||
        evaluation.high_object_count != 1 ||
        evaluation.low_object_count != 1) {
        return fail("one-millimetre track pair was not detected");
    }

    ClearanceCopperObject safe_low_track = low_track;
    safe_low_track.y_mil =
        10.0 + 2.6 / 0.0254;
    safe_low_track.y2_mil = safe_low_track.y_mil;
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            defaults, {high_track, safe_low_track});
    if (!evaluation.findings.empty()) {
        return fail("2.6mm track spacing should pass 2.54mm");
    }

    ClearanceCopperObject bottom_low_track = low_track;
    bottom_low_track.layer = "2";
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            defaults, {high_track, bottom_low_track});
    if (evaluation.findings.size() != 1) {
        return fail("projected mode should compare different layers");
    }
    HighLowVoltageConfig same_layer = defaults;
    same_layer.layer_mode =
        HighLowVoltageLayerMode::SameLayer;
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            same_layer, {high_track, bottom_low_track});
    if (!evaluation.findings.empty() ||
        evaluation.layer_skipped_pairs != 1) {
        return fail("same-layer mode did not skip cross-layer pair");
    }

    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            defaults,
            {high_track,
             track("l2", "220V", 0.0, 0.0, 1000.0, 0.0, 10.0)});
    if (!evaluation.findings.empty() ||
        evaluation.low_object_count != 0) {
        return fail("same-net track pair should be ignored");
    }

    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            defaults,
            {high_track,
             track("h2", "HV_B", 0.0, edge_offsets,
                   1000.0, edge_offsets, 10.0)});
    if (!evaluation.findings.empty()) {
        return fail("two high-voltage nets should not be compared");
    }

    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            defaults,
            {track("l3", "3V3", 0.0, 0.0,
                   1000.0, 0.0, 10.0),
             track("l4", "5V", 0.0, edge_offsets,
                   1000.0, edge_offsets, 10.0)});
    if (!evaluation.findings.empty() ||
        evaluation.high_object_count != 0 ||
        evaluation.low_object_count != 2) {
        return fail("two low-voltage nets should not be compared");
    }

    ClearanceCopperObject overlapping_low = low_track;
    overlapping_low.y_mil = 0.0;
    const auto overlap =
        eda_fixer::measure_copper_clearance(
            high_track, overlapping_low);
    if (!overlap.overlap || overlap.edge_gap_mm != 0.0) {
        return fail("copper overlap was not reported");
    }

    std::vector<HighLowVoltageFinding> grouped_findings;
    for (int index = 0; index < 12; ++index) {
        const double gap = index < 2
            ? 0.0
            : 0.10 + index * 0.05;
        grouped_findings.push_back(safety_finding(
            "220V", "3V3",
            "h" + std::to_string(index),
            "l" + std::to_string(index),
            gap, index < 2));
    }
    grouped_findings.push_back(safety_finding(
        "220V", "GND", "hg1", "lg1", 0.02));
    grouped_findings.push_back(safety_finding(
        "220V", "GND", "hg2", "lg2", 0.03));
    grouped_findings.push_back(safety_finding(
        "HV_B", "GND", "hb1", "lb1", 0.50));

    const auto groups =
        eda_fixer::group_high_low_voltage_findings(
            grouped_findings, 3);
    if (groups.size() != 3 ||
        groups[0].high_net != "220V" ||
        groups[0].low_net != "3V3" ||
        groups[0].violation_count != 12 ||
        groups[0].overlap_count != 2 ||
        groups[0].worst_findings.size() != 3 ||
        groups[0].worst_findings[0].measurement
                .edge_gap_mm != 0.0 ||
        groups[0].worst_findings[1].measurement
                .edge_gap_mm >
            groups[0].worst_findings[2].measurement
                .edge_gap_mm ||
        groups[1].high_net != "220V" ||
        groups[1].low_net != "GND" ||
        groups[1].violation_count != 2 ||
        groups[2].high_net != "HV_B" ||
        groups[2].low_net != "GND") {
        return fail("network-pair grouping mismatch");
    }

    const auto groups_without_details =
        eda_fixer::group_high_low_voltage_findings(
            grouped_findings, 0);
    if (groups_without_details.size() != 3 ||
        !groups_without_details[0].worst_findings.empty() ||
        !nearly_equal(
            groups_without_details[0]
                .worst_measurement.edge_gap_mm,
            0.0)) {
        return fail("zero-detail grouping mismatch");
    }

    const ClearanceCopperObject high_via =
        via("hv1", "220V", 0.0, 0.0, 20.0);
    const ClearanceCopperObject low_track_from_via =
        track("lv1", "5V", 0.0, 15.0 + one_mm_mil,
              500.0, 15.0 + one_mm_mil, 10.0);
    const auto via_gap =
        eda_fixer::measure_copper_clearance(
            high_via, low_track_from_via);
    if (!nearly_equal(via_gap.edge_gap_mm, 1.0) ||
        via_gap.geometry_quality_a != "exact-via-circle" ||
        via_gap.geometry_quality_b != "exact-track-capsule") {
        return fail("via-to-track copper edge clearance mismatch");
    }

    const ClearanceCopperObject high_arc =
        arc("arc1", "220V",
            -200.0, 0.0, 0.0, -200.0, 90.0, 10.0);
    const ClearanceCopperObject low_arc_track =
        track(
            "larc", "3V3",
            -100.0, -200.0 - 10.0 - one_mm_mil,
            100.0, -200.0 - 10.0 - one_mm_mil,
            10.0);
    const auto arc_gap =
        eda_fixer::measure_copper_clearance(
            high_arc, low_arc_track);
    if (!std::isfinite(arc_gap.edge_gap_mm) ||
        arc_gap.edge_gap_mm > 1.0 + 1e-6 ||
        arc_gap.edge_gap_mm < 0.99 ||
        arc_gap.geometry_quality_a !=
            "conservative-arc-capsule-chain" ||
        arc_gap.measurement_quality !=
            "conservative-2d-copper-edge") {
        return fail("conservative arc clearance mismatch");
    }
    const ClearanceCopperObject clockwise_arc =
        arc("arc2", "220V",
            -200.0, 0.0, 0.0, 200.0, -90.0, 10.0);
    const ClearanceCopperObject clockwise_low_track =
        track(
            "lcw", "3V3",
            -100.0, 200.0 + 10.0 + one_mm_mil,
            100.0, 200.0 + 10.0 + one_mm_mil,
            10.0);
    const auto clockwise_arc_gap =
        eda_fixer::measure_copper_clearance(
            clockwise_arc, clockwise_low_track);
    if (!std::isfinite(clockwise_arc_gap.edge_gap_mm) ||
        clockwise_arc_gap.edge_gap_mm > 1.0 + 1e-6 ||
        clockwise_arc_gap.edge_gap_mm < 0.99) {
        return fail("clockwise arc center calculation mismatch");
    }
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            defaults, {high_arc, low_arc_track});
    if (evaluation.findings.size() != 1 ||
        evaluation.high_object_count != 1) {
        return fail("arc-to-track pair was not detected");
    }
    ClearanceCopperObject bottom_arc_track = low_arc_track;
    bottom_arc_track.layer = "2";
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            same_layer, {high_arc, bottom_arc_track});
    if (!evaluation.findings.empty() ||
        evaluation.layer_skipped_pairs != 1) {
        return fail("same-layer mode did not skip cross-layer arc");
    }
    const ClearanceCopperObject invalid_arc =
        arc("bad-arc", "220V",
            -200.0, 0.0, 0.0, -200.0, 360.0, 10.0);
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            defaults, {invalid_arc, low_arc_track});
    if (!evaluation.findings.empty() ||
        evaluation.unsupported_object_count != 1) {
        return fail("full-circle arc should be unsupported");
    }

    const ClearanceCopperObject high_pour =
        pour("pour1", "220V", "1", {
            {{0.0, 0.0}, {100.0, 0.0},
             {100.0, 100.0}, {0.0, 100.0}},
        });
    const ClearanceCopperObject low_above_pour =
        track(
            "lpour", "3V3",
            10.0, 100.0 + 5.0 + one_mm_mil,
            90.0, 100.0 + 5.0 + one_mm_mil,
            10.0);
    const auto pour_gap =
        eda_fixer::measure_copper_clearance(
            high_pour, low_above_pour);
    if (!nearly_equal(pour_gap.edge_gap_mm, 1.0) ||
        pour_gap.overlap ||
        pour_gap.geometry_quality_a !=
            "sampled-pour-boundary-step-2mil" ||
        pour_gap.measurement_quality !=
            "sampled-2d-copper-edge") {
        return fail("pour-to-track clearance mismatch");
    }
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            defaults, {high_pour, low_above_pour});
    if (evaluation.findings.size() != 1) {
        return fail("pour-to-track pair was not detected");
    }
    ClearanceCopperObject bottom_pour_track =
        low_above_pour;
    bottom_pour_track.layer = "2";
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            same_layer, {high_pour, bottom_pour_track});
    if (!evaluation.findings.empty() ||
        evaluation.layer_skipped_pairs != 1) {
        return fail("same-layer mode did not skip cross-layer pour");
    }

    const ClearanceCopperObject holed_pour =
        pour("pour-hole", "220V", "1", {
            {{0.0, 0.0}, {100.0, 0.0},
             {100.0, 100.0}, {0.0, 100.0}},
            {{30.0, 30.0}, {30.0, 70.0},
             {70.0, 70.0}, {70.0, 30.0}},
        });
    const ClearanceCopperObject track_in_hole =
        track(
            "lhole", "3V3",
            40.0, 50.0, 60.0, 50.0, 10.0);
    const auto hole_gap =
        eda_fixer::measure_copper_clearance(
            holed_pour, track_in_hole);
    if (hole_gap.overlap ||
        !nearly_equal(hole_gap.edge_gap_mm, 0.127)) {
        return fail("pour hole winding mismatch");
    }

    const ClearanceCopperObject via_inside_pour =
        via("vinside", "3V3", 50.0, 50.0, 10.0);
    const auto pour_via_overlap =
        eda_fixer::measure_copper_clearance(
            high_pour, via_inside_pour);
    if (!pour_via_overlap.overlap ||
        pour_via_overlap.edge_gap_mm != 0.0) {
        return fail("via inside pour was not reported as overlap");
    }

    const double second_pour_left = 100.0 + one_mm_mil;
    const ClearanceCopperObject low_pour =
        pour("pour2", "3V3", "1", {
            {{second_pour_left, 0.0},
             {second_pour_left + 50.0, 0.0},
             {second_pour_left + 50.0, 50.0},
             {second_pour_left, 50.0}},
        });
    const auto pour_pour_gap =
        eda_fixer::measure_copper_clearance(
            high_pour, low_pour);
    if (!nearly_equal(pour_pour_gap.edge_gap_mm, 1.0) ||
        pour_pour_gap.overlap) {
        return fail("pour-to-pour clearance mismatch");
    }

    ClearanceCopperObject primitive_fill = high_pour;
    primitive_fill.kind = "Fill";
    primitive_fill.primitive_id = "fill1";
    primitive_fill.pour_id.clear();
    primitive_fill.geometry_quality =
        "sampled-primitive-fill-boundary-step-2mil";
    const auto fill_gap =
        eda_fixer::measure_copper_clearance(
            primitive_fill, low_above_pour);
    if (!nearly_equal(fill_gap.edge_gap_mm, 1.0) ||
        fill_gap.geometry_quality_a !=
            "sampled-primitive-fill-boundary-step-2mil") {
        return fail("primitive fill clearance mismatch");
    }

    ClearanceCopperObject grid_pour;
    grid_pour.kind = "Pour";
    grid_pour.primitive_id = "grid-pour";
    grid_pour.pour_id = "grid-border";
    grid_pour.net = "220V";
    grid_pour.layer = "1";
    grid_pour.stroke_width_mil = 10.0;
    grid_pour.geometry_quality =
        "conservative-poured-grid-stroke-step-2mil";
    grid_pour.stroke_paths = {
        {{0.0, 0.0}, {0.0, 1000.0}},
        {{1000.0, 0.0}, {1000.0, 1000.0}},
    };
    const ClearanceCopperObject low_grid_track =
        track("lgrid", "3V3",
              11.0 + one_mm_mil, 0.0,
              11.0 + one_mm_mil, 1000.0, 10.0);
    const auto grid_gap =
        eda_fixer::measure_copper_clearance(
            grid_pour, low_grid_track);
    if (!nearly_equal(grid_gap.edge_gap_mm, 1.0) ||
        grid_gap.geometry_quality_a !=
            "conservative-poured-grid-stroke-step-2mil" ||
        grid_gap.measurement_quality !=
            "conservative-2d-copper-edge") {
        return fail("poured grid stroke clearance mismatch");
    }
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            defaults, {grid_pour, low_grid_track});
    if (evaluation.findings.size() != 1) {
        return fail("poured grid pair was not detected");
    }

    const ClearanceCopperObject high_rect =
        pad("hp1", "220V", "RECT", 0.0, 0.0,
            20.0, 20.0);
    const ClearanceCopperObject low_rect =
        pad("lp1", "3V3", "RECT", 20.0 + one_mm_mil, 0.0,
            20.0, 20.0);
    const auto rect_gap =
        eda_fixer::measure_copper_clearance(
            high_rect, low_rect);
    if (!nearly_equal(rect_gap.edge_gap_mm, 1.0) ||
        rect_gap.geometry_quality_a !=
            "exact-oriented-pad-rect") {
        return fail("oriented rectangular pad clearance mismatch");
    }

    const ClearanceCopperObject high_rounded_capsule =
        pad("hrc", "220V", "RECT", 0.0, 0.0,
            40.0, 20.0, 0.0, "", "", 100.0);
    const ClearanceCopperObject low_wide_rect =
        pad("lwr", "3V3", "RECT",
            40.0 + one_mm_mil, 0.0, 40.0, 20.0);
    const auto rounded_capsule_gap =
        eda_fixer::measure_copper_clearance(
            high_rounded_capsule, low_wide_rect);
    if (!nearly_equal(
            rounded_capsule_gap.edge_gap_mm, 1.0) ||
        rounded_capsule_gap.geometry_quality_a !=
            "exact-pad-rounded-rect-capsule") {
        return fail("rounded rectangle capsule mismatch");
    }

    const ClearanceCopperObject high_rounded_circle =
        pad("hrcircle", "220V", "RECT", 0.0, 0.0,
            20.0, 20.0, 0.0, "", "", 100.0);
    const ClearanceCopperObject low_circle_pad =
        pad("lcp", "3V3", "ELLIPSE",
            20.0 + one_mm_mil, 0.0, 20.0, 20.0);
    const auto rounded_circle_gap =
        eda_fixer::measure_copper_clearance(
            high_rounded_circle, low_circle_pad);
    if (!nearly_equal(
            rounded_circle_gap.edge_gap_mm, 1.0) ||
        rounded_circle_gap.geometry_quality_a !=
            "exact-pad-rounded-rect-circle") {
        return fail("rounded square circle mismatch");
    }

    const ClearanceCopperObject high_partial_round =
        pad("hpr", "220V", "RECT", 0.0, 0.0,
            40.0, 20.0, 0.0, "", "", 50.0);
    const auto partial_round_gap =
        eda_fixer::measure_copper_clearance(
            high_partial_round, low_wide_rect);
    if (partial_round_gap.edge_gap_mm >
            1.0 + 1e-6 ||
        partial_round_gap.geometry_quality_a !=
            "conservative-polygon-pad-rounded-rect-32" ||
        partial_round_gap.measurement_quality !=
            "conservative-2d-copper-edge") {
        return fail("partial rounded rectangle mismatch");
    }

    const ClearanceCopperObject high_regular_polygon =
        pad("hngon", "220V", "NGON", 0.0, 0.0,
            40.0, 40.0, 0.0, "", "", 0.0, 6);
    const ClearanceCopperObject low_ngon_circle =
        pad("lngon", "3V3", "ELLIPSE",
            40.0 + one_mm_mil, 0.0, 40.0, 40.0);
    const auto regular_polygon_gap =
        eda_fixer::measure_copper_clearance(
            high_regular_polygon, low_ngon_circle);
    if (!nearly_equal(
            regular_polygon_gap.edge_gap_mm, 1.0) ||
        regular_polygon_gap.geometry_quality_a !=
            "conservative-pad-regular-polygon-circle-6") {
        return fail("regular polygon pad mismatch");
    }
    const ClearanceCopperObject assumed_ngon =
        pad("hngon-assumed", "220V", "NGON", 0.0, 0.0,
            40.0, 40.0, 0.0, "", "", 0.0, 0);
    const auto assumed_ngon_gap =
        eda_fixer::measure_copper_clearance(
            assumed_ngon, low_ngon_circle);
    if (!nearly_equal(
            assumed_ngon_gap.edge_gap_mm, 1.0) ||
        assumed_ngon_gap.geometry_quality_a !=
            "assumed-pad-ngon-circle" ||
        assumed_ngon_gap.measurement_quality !=
            "partially-assumed-2d-copper-edge") {
        return fail("missing NGON side count fallback mismatch");
    }

    ClearanceCopperObject multi_layer_pad = low_rect;
    multi_layer_pad.layer = "12";
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            same_layer, {high_rect, multi_layer_pad});
    if (evaluation.findings.size() != 1 ||
        evaluation.layer_skipped_pairs != 0) {
        return fail("same-layer mode should include MULTI pads");
    }

    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            same_layer, {high_via, low_track_from_via});
    if (evaluation.findings.size() != 1) {
        return fail("same-layer mode should include through vias");
    }

    ClearanceCopperObject rotated_rect = low_rect;
    rotated_rect.rotation_deg = 45.0;
    const auto rotated_gap =
        eda_fixer::measure_copper_clearance(
            high_rect, rotated_rect);
    if (rotated_gap.edge_gap_mm >= rect_gap.edge_gap_mm) {
        return fail("pad rotation did not affect clearance");
    }

    const ClearanceCopperObject high_oval =
        pad("ho1", "220V", "OVAL", 0.0, 0.0,
            40.0, 20.0);
    const ClearanceCopperObject low_oval =
        pad("lo1", "3V3", "OVAL", 40.0 + one_mm_mil, 0.0,
            40.0, 20.0);
    const auto oval_gap =
        eda_fixer::measure_copper_clearance(
            high_oval, low_oval);
    if (!nearly_equal(oval_gap.edge_gap_mm, 1.0) ||
        oval_gap.geometry_quality_a != "exact-pad-obround") {
        return fail("obround pad clearance mismatch");
    }

    const ClearanceCopperObject high_ellipse =
        pad("he1", "220V", "ELLIPSE", 0.0, 0.0,
            40.0, 20.0);
    const ClearanceCopperObject low_ellipse =
        pad("le1", "3V3", "ELLIPSE", 40.0 + one_mm_mil, 0.0,
            40.0, 20.0);
    const auto ellipse_gap =
        eda_fixer::measure_copper_clearance(
            high_ellipse, low_ellipse);
    if (!(ellipse_gap.edge_gap_mm <= 1.0 + 1e-6) ||
        ellipse_gap.measurement_quality !=
            "conservative-2d-copper-edge") {
        return fail("ellipse approximation was not conservative");
    }

    HighLowVoltageConfig half_mm = defaults;
    half_mm.clearance_mm = 0.5;
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            half_mm, {high_track, low_track});
    if (!evaluation.findings.empty()) {
        return fail("configured threshold change was ignored");
    }

    HighLowVoltageConfig excluded = defaults;
    excluded.excluded_designator_patterns = {"OK*"};
    excluded.excluded_component_patterns = {"*optocoupler*"};
    const ClearanceCopperObject isolated_pad =
        pad("op1", "3V3", "RECT", 20.0 + one_mm_mil, 0.0,
            20.0, 20.0, 0.0, "OK1", "AC Optocoupler");
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            excluded, {high_rect, isolated_pad});
    if (!evaluation.findings.empty() ||
        evaluation.excluded_object_count != 1) {
        return fail("excluded isolation component was not skipped");
    }

    const ClearanceCopperObject unsupported =
        pad("bad1", "3V3", "CUSTOM_HEX", 20.0 + one_mm_mil,
            0.0, 20.0, 20.0);
    evaluation =
        eda_fixer::evaluate_high_low_voltage_clearance(
            defaults, {high_rect, unsupported});
    if (!evaluation.findings.empty() ||
        evaluation.unsupported_object_count != 1) {
        return fail("unsupported pad shape was not diagnosed");
    }

    std::cout << "safety clearance tests passed\n";
    return 0;
}
