#!/usr/bin/env python3
import importlib.util
import sys
from pathlib import Path


root = Path(__file__).resolve().parents[1]
script = root / "scripts/safety_reference_runner.py"
spec = importlib.util.spec_from_file_location(
    "safety_reference_runner", script
)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


def synthetic_report(mode, nets):
    contract = module.expected_contract(mode, nets)
    pcb_contract = contract["pcb"]
    pcb = {
        "highLowVoltageLayerMode": pcb_contract["layerMode"],
        "highLowVoltageLayerAware": pcb_contract["layerAware"],
        "highLowVoltageLayerSkippedPairs": pcb_contract[
            "layerSkippedPairs"
        ],
        "highLowVoltageAnalyzedPairs": pcb_contract["analyzedPairs"],
        "highLowVoltageViolatingPairs": pcb_contract[
            "violatingPairs"
        ],
        "highLowVoltageOverlappingPairs": pcb_contract[
            "overlappingPairs"
        ],
        "highLowVoltageGroupCount": pcb_contract["groupCount"],
        "highLowVoltageDiagnostics": pcb_contract["diagnostics"],
        "highLowVoltageCandidateCount": pcb_contract["candidateCount"],
        "highLowVoltageHighObjects": pcb_contract["highObjects"],
        "highLowVoltageLowObjects": pcb_contract["lowObjects"],
        "highLowVoltageExcludedObjects": pcb_contract[
            "excludedObjects"
        ],
        "highLowVoltageUnsupportedObjects": pcb_contract[
            "unsupportedObjects"
        ],
        "highLowVoltagePourCheck": "included",
    }
    issues = []
    for key, expected in contract["groups"].items():
        high_net, low_net = key.split("|", 1)
        worst_pairs = []
        if (
            high_net == nets["high"]
            and low_net == nets["low3v3"]
        ):
            worst_pairs = [
                {
                    "highVoltageObject": {"kind": "Track"},
                    "lowVoltageObject": {
                        "kind": "Pad",
                        "padShape": "RECT",
                        "padCornerRound": 50.0,
                    },
                },
                {
                    "highVoltageObject": {"kind": "Track"},
                    "lowVoltageObject": {
                        "kind": "Pad",
                        "padShape": "NGON",
                        "padSides": 6,
                    },
                },
            ]
        if (
            high_net == nets["high"]
            and low_net == nets["lowGnd"]
        ):
            worst_pairs = [
                {
                    "highVoltageObject": {"kind": "Track"},
                    "lowVoltageObject": {
                        "kind": "Pad",
                        "padShape": "ELLIPSE",
                    },
                },
                {
                    "highVoltageObject": {
                        "kind": "Arc",
                        "arcAngleDeg": 90.0,
                    },
                    "lowVoltageObject": {"kind": "Track"},
                },
            ]
        if (
            high_net == nets["high"]
            and low_net == nets["pour"]
        ):
            worst_pairs = [{
                "highVoltageObject": {"kind": "Track"},
                "lowVoltageObject": {
                    "kind": "Pour",
                    "pourId": "border1",
                },
            }]
        issues.append({
            "code": "HIGH_LOW_VOLTAGE_CLEARANCE",
            "policy": {"level": "refuse"},
            "evidence": {
                "highVoltageNet": high_net,
                "lowVoltageNet": low_net,
                "violationCount": expected["violationCount"],
                "overlappingPairCount": expected[
                    "overlappingPairCount"
                ],
                "reportedPairCount": expected["reportedPairCount"],
                "omittedPairCount": expected["omittedPairCount"],
                "copperEdgeGapMm": expected.get(
                    "worstGapMm", 0.5
                ),
                "layerMode": mode,
                "layerAware": mode == "same-layer",
                "prototypeAllowed": False,
                "worstObjectPairs": worst_pairs,
            },
        })
    return {"pcb": pcb, "issues": issues}


nets = module.reference_nets("TEST1234")
for mode in ("projected", "same-layer"):
    result = module.validate_reference_report(
        mode, nets, synthetic_report(mode, nets)
    )
    assert result["passed"], result["failures"]
    broken = synthetic_report(mode, nets)
    broken["pcb"]["highLowVoltageLayerSkippedPairs"] = 99
    failed = module.validate_reference_report(mode, nets, broken)
    assert not failed["passed"]
    assert any(
        item["name"] == "pcb.highLowVoltageLayerSkippedPairs"
        for item in failed["failures"]
    )

snapped = synthetic_report("same-layer", nets)
gnd_key = f"{nets['high']}|{nets['lowGnd']}"
for issue in snapped["issues"]:
    if (
        issue["evidence"]["highVoltageNet"] == nets["high"]
        and issue["evidence"]["lowVoltageNet"] == nets["lowGnd"]
    ):
        issue["evidence"]["copperEdgeGapMm"] = 1.00076
snapped_result = module.validate_reference_report(
    "same-layer", nets, snapped
)
assert snapped_result["passed"], snapped_result["failures"]

js = module.build_injection_js(nets)
assert "pcb_PrimitiveLine.create" in js
assert "pcb_PrimitivePad.create" in js
assert "pcb_PrimitiveVia.create" in js
assert "pcb_PrimitiveArc.create" in js
assert "pcb_PrimitivePour.create" in js
assert "rebuildCopperRegionsByLayer" in js
assert "centerY + size / 2" in js
assert 'pourPlacementMode: "pcb-y-up-times10"' in js
assert "Number(box.minX) * 10" in js
assert "Number(box.minY) * 10" in js
assert "flipY" not in js
assert "12, \"1\"" in js
assert "config.high" in js
assert "config.low3v3" in js
assert "config.lowGnd" in js
assert "pcb_Document.save" in js
assert "dmt_Project.save" in js
assert "persistedToDisk" in js
runner_source = script.read_text(encoding="utf-8")
assert "--export-project" in runner_source
assert "exportedProject" in runner_source
assert (
    "exported project is missing injected reference"
    in runner_source
)

detect_cpp_source = (root / "src/detect.cpp").read_text(
    encoding="utf-8"
)
assert "x: Number(x) * 10, y: Number(y) * 10" in detect_cpp_source
assert "highLowVoltageFromSource(x + width, y - height)" in (
    detect_cpp_source
)
assert "highLowVoltageFromSource(x, y - height)" in detect_cpp_source
assert "highLowVoltageFromSource(x + width, y + height)" not in (
    detect_cpp_source
)
assert "highLowVoltageFromSvg" not in detect_cpp_source

detect_all_source = (root / "scripts/detect_all.py").read_text(
    encoding="utf-8"
)
assert "--stream-progress" in detect_all_source
assert "select_visual_issue" in script.read_text(encoding="utf-8")
assert "capture_safety_visual" in script.read_text(encoding="utf-8")
assert "resolve_capture_context" in script.read_text(encoding="utf-8")
assert "visual_capture" in script.read_text(encoding="utf-8")
assert "--visual-evidence" in script.read_text(encoding="utf-8")

visual_issue = module.select_visual_issue({
    "issues": [
        {
            "code": "HIGH_LOW_VOLTAGE_CLEARANCE",
            "issueId": "far",
            "evidence": {
                "highVoltageObject": {},
                "lowVoltageObject": {},
                "copperEdgeGapMm": 1.0,
            },
        },
        {
            "code": "HIGH_LOW_VOLTAGE_CLEARANCE",
            "issueId": "danger",
            "evidence": {
                "highVoltageObject": {},
                "lowVoltageObject": {},
                "copperEdgeGapMm": 0.2,
                "copperOverlap": True,
            },
        },
    ],
})
assert visual_issue["issueId"] == "danger"
assert module.select_visual_issue({"issues": []}) is None
assert module.parse_arguments([
    "project.eprj3", "--visual-evidence",
]).visual_evidence is True
export_args = module.parse_arguments([
    "project.eprj3",
    "--export-project",
    "demo-board",
])
assert export_args.export_project == "demo-board"

visual_report = {
    "generatedAtUnix": 1,
    "project": {"sourcePath": "project.eprj3"},
    "summary": {
        "sourceUnchanged": True,
        "sessionClosed": True,
        "passed": True,
    },
    "modes": {
        "projected": {
            "passed": True,
            "observed": {
                "violatingPairs": 1,
                "layerSkippedPairs": 0,
                "groupCount": 1,
                "overlappingPairs": 0,
            },
            "failures": [],
        },
        "same-layer": {
            "passed": True,
            "observed": {
                "violatingPairs": 1,
                "layerSkippedPairs": 0,
                "groupCount": 1,
                "overlappingPairs": 0,
            },
            "failures": [],
        },
    },
    "visualEvidence": {
        "items": {
            "projected": {
                "captured": True,
                "imageFile": "safety-evidence-projected.png",
                "highVoltageNet": "HIGH",
                "lowVoltageNet": "LOW",
                "copperEdgeGapMm": 0.2,
                "requiredClearanceMm": 2.54,
                "copperOverlap": False,
                "annotationMode": "safety-copper-pair",
            },
        },
    },
}
rendered = module.render_markdown(visual_report)
assert "## 视觉证据" in rendered
assert "![projected 强电弱电安全证据](safety-evidence-projected.png)" in rendered

projected = module.expected_contract("projected", nets)
same_layer = module.expected_contract("same-layer", nets)
assert projected["pcb"]["candidateCount"] == 19
assert projected["pcb"]["highObjects"] == 9
assert projected["pcb"]["lowObjects"] == 10
assert projected["pcb"]["violatingPairs"] == 8
assert projected["pcb"]["analyzedPairs"] == 8
assert projected["pcb"]["overlappingPairs"] == 1
assert projected["pcb"]["groupCount"] == 3
assert same_layer["pcb"]["candidateCount"] == 19
assert same_layer["pcb"]["violatingPairs"] == 7
assert same_layer["pcb"]["analyzedPairs"] == 7
assert same_layer["pcb"]["groupCount"] == 3
assert same_layer["pcb"]["layerSkippedPairs"] == 1
assert same_layer["pcb"]["overlappingPairs"] == 0

print("safety reference runner contract tests passed")
