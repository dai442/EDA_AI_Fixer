#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


stackup = load_module(
    "eight_layer_stackup",
    SCRIPTS / "eight_layer_stackup.py",
)
board_runner = load_module(
    "eight_layer_board_runner",
    SCRIPTS / "eight_layer_board_runner.py",
)


def encode_record(
    record_type: str,
    numeric_id: int,
    payload: dict[str, Any],
    ticket: int,
) -> str:
    head = {
        "id": json.dumps(
            [record_type, numeric_id],
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        "ticket": ticket,
        "type": record_type,
    }
    return (
        json.dumps(head, ensure_ascii=False, separators=(",", ":"))
        + "||"
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        + "|"
    )


def write_toy_pcb(path: Path) -> None:
    records = [
        encode_record(
            "DOCHEAD",
            0,
            {
                "docType": "PCB",
                "uuid": "11111111-1111-4111-8111-111111111111",
            },
            1,
        )
    ]
    ticket = 2

    layer_rows = [
        (1, "TOP"),
        (2, "BOTTOM"),
        *((layer_id, "SIGNAL") for layer_id in range(15, 21)),
        *((layer_id, "SUBSTRATE") for layer_id in range(361, 368)),
    ]
    for layer_id, layer_type in layer_rows:
        records.append(
            encode_record(
                "LAYER",
                layer_id,
                {
                    "layerType": layer_type,
                    "name": f"Layer{layer_id}",
                    "use": False,
                    "show": False,
                },
                ticket,
            )
        )
        ticket += 1

    for layer_id in (1, 361):
        payload = stackup.STACK_BY_ID[layer_id]["payload"]
        records.append(
            encode_record(
                "LAYER_PHYS",
                layer_id,
                payload,
                ticket,
            )
        )
        ticket += 1

    # Intentionally omit the final newline to cover the real epcb2 quirk.
    path.write_text("\n".join(records), encoding="utf-8")


# Stackup contract and real-format patch round trip.
assert tuple(layer_id for layer_id, _, _ in stackup.COPPER_LAYERS) == (
    1,
    15,
    16,
    17,
    18,
    19,
    20,
    2,
)
assert stackup.EXPECTED_COPPER_ORDER == (1, 15, 16, 17, 18, 19, 20, 2)
assert stackup.EXPECTED_DIELECTRIC_ORDER == (
    361,
    362,
    363,
    364,
    365,
    366,
    367,
)
assert len(stackup.STACK_ROWS) == 21
assert abs(
    stackup.EXPECTED_TOTAL_THICKNESS_MM - 1.6000222
) < 0.000001

with tempfile.TemporaryDirectory() as temp_dir:
    pcb_path = Path(temp_dir) / "toy.epcb2"
    write_toy_pcb(pcb_path)

    before = stackup.inspect_epcb2_stackup(pcb_path)
    before_doc = before["documents"][0]
    assert before_doc["layerCount"] == 0
    assert before_doc["layerPhysCount"] == 2

    patched = stackup.patch_epcb2_stackup(pcb_path)
    assert patched["patchedDocs"] == 1
    after_doc = patched["documents"][0]
    assert after_doc["layerCount"] == 8
    assert tuple(after_doc["copperOrder"]) == stackup.EXPECTED_COPPER_ORDER
    assert tuple(after_doc["physicalOrder"]) == stackup.EXPECTED_PHYSICAL_ORDER
    assert tuple(after_doc["dielectricOrder"]) == (
        stackup.EXPECTED_DIELECTRIC_ORDER
    )
    assert after_doc["layerPhysCount"] == 21
    assert abs(after_doc["totalThicknessMm"] - 1.600022) < 0.0001

    first_text = pcb_path.read_text(encoding="utf-8")
    assert first_text.endswith("\n")

    _, blocks = stackup._load_blocks(first_text)
    pcb_block = next(
        block for block in blocks if block["docType"] == "PCB"
    )
    physical_ids = [
        stackup._record_numeric_id(entry["record"]["head"])
        for entry in pcb_block["lines"]
        if entry["record"]
        and entry["record"]["head"].get("type") == "LAYER_PHYS"
    ]
    assert len(physical_ids) == 21
    assert len(set(physical_ids)) == 21

    second = stackup.patch_epcb2_stackup(pcb_path)
    assert second["documents"][0]["layerPhysCount"] == 21
    assert pcb_path.read_text(encoding="utf-8") == first_text


# Deterministic cases, rules and injection contract.
cases = stackup.build_cases("TEST1234")
assert cases["token"] == "TEST1234"
assert len(cases["sameLayer"]) == 8
assert len(cases["crossLayer"]) == 4
assert [item["layerId"] for item in cases["sameLayer"]] == [
    1,
    15,
    16,
    17,
    18,
    19,
    20,
    2,
]
assert [
    (item["highLayerId"], item["lowLayerId"])
    for item in cases["crossLayer"]
] == [(1, 2), (15, 20), (16, 19), (17, 18)]
assert len(cases["highNets"]) == 12
assert len(cases["lowNets"]) == 12
assert len(set(cases["highNets"] + cases["lowNets"])) == 24
assert all(
    net.startswith("EDA8_HV_TEST1234_")
    for net in cases["highNets"]
)
assert all(
    net.startswith("EDA8_LV_TEST1234_")
    for net in cases["lowNets"]
)

for mode in ("projected", "same-layer"):
    rules = stackup.rules_for_mode(mode, cases)
    config = rules["highLowVoltage"]
    assert config["enabled"] is True
    assert config["clearanceMm"] == 2.54
    assert config["layerMode"] == mode
    assert len(config["highVoltageNetPatterns"]) == 12
    assert len(config["lowVoltageNetPatterns"]) == 12

injection_js = stackup.build_injection_js(cases)
for marker in (
    "config.sameLayer",
    "config.crossLayer",
    "pcb_PrimitiveLine.create",
    "pcb_Document.save",
    "dmt_Project.save",
    "persistedToDisk",
    "EDA8_HV_TEST1234_S_INNER3",
):
    assert marker in injection_js, marker


# Detection validation contract.
EXPECTED = {
    "projected": {
        "layerMode": "projected",
        "layerAware": False,
        "layerSkippedPairs": 0,
        "analyzedPairs": 12,
        "violatingPairs": 12,
        "overlappingPairs": 4,
        "groupCount": 12,
        "diagnostics": 12,
        "candidateCount": 24,
        "highObjects": 12,
        "lowObjects": 12,
        "excludedObjects": 0,
        "unsupportedObjects": 0,
    },
    "same-layer": {
        "layerMode": "same-layer",
        "layerAware": True,
        "layerSkippedPairs": 4,
        "analyzedPairs": 8,
        "violatingPairs": 8,
        "overlappingPairs": 0,
        "groupCount": 8,
        "diagnostics": 8,
        "candidateCount": 24,
        "highObjects": 12,
        "lowObjects": 12,
        "excludedObjects": 0,
        "unsupportedObjects": 0,
    },
}
PCB_FIELDS = {
    "layerMode": "highLowVoltageLayerMode",
    "layerAware": "highLowVoltageLayerAware",
    "layerSkippedPairs": "highLowVoltageLayerSkippedPairs",
    "analyzedPairs": "highLowVoltageAnalyzedPairs",
    "violatingPairs": "highLowVoltageViolatingPairs",
    "overlappingPairs": "highLowVoltageOverlappingPairs",
    "groupCount": "highLowVoltageGroupCount",
    "diagnostics": "highLowVoltageDiagnostics",
    "candidateCount": "highLowVoltageCandidateCount",
    "highObjects": "highLowVoltageHighObjects",
    "lowObjects": "highLowVoltageLowObjects",
    "excludedObjects": "highLowVoltageExcludedObjects",
    "unsupportedObjects": "highLowVoltageUnsupportedObjects",
}


def issue(
    high_net: str,
    low_net: str,
    high_layer: int,
    low_layer: int,
    mode: str,
    overlap: bool,
) -> dict[str, Any]:
    return {
        "code": "HIGH_LOW_VOLTAGE_CLEARANCE",
        "policy": {"level": "refuse"},
        "evidence": {
            "highVoltageNet": high_net,
            "lowVoltageNet": low_net,
            "highVoltageObject": {
                "kind": "Track",
                "layer": str(high_layer),
            },
            "lowVoltageObject": {
                "kind": "Track",
                "layer": str(low_layer),
            },
            "copperOverlap": overlap,
            "copperEdgeGapMm": 1.0,
            "layerMode": mode,
            "layerAware": mode == "same-layer",
            "prototypeAllowed": False,
        },
    }


def synthetic_detection(mode: str) -> dict[str, Any]:
    counts = EXPECTED[mode]
    pcb = {PCB_FIELDS[key]: value for key, value in counts.items()}
    pcb["highLowVoltageCheckPerformed"] = True
    pcb["highLowVoltagePourCheck"] = "included"

    issues = [
        issue(
            item["highNet"],
            item["lowNet"],
            item["layerId"],
            item["layerId"],
            mode,
            False,
        )
        for item in cases["sameLayer"]
    ]
    if mode == "projected":
        issues.extend(
            issue(
                item["highNet"],
                item["lowNet"],
                item["highLayerId"],
                item["lowLayerId"],
                mode,
                True,
            )
            for item in cases["crossLayer"]
        )
    return {"pcb": pcb, "issues": issues}


for mode in ("projected", "same-layer"):
    empty = stackup.validate_detection(
        mode,
        cases,
        {"pcb": {}, "issues": []},
    )
    assert empty["summary"]["expected"] == EXPECTED[mode]
    assert not empty["passed"]

    result = stackup.validate_detection(
        mode,
        cases,
        synthetic_detection(mode),
    )
    assert result["passed"], result["failures"]

broken_counts = synthetic_detection("same-layer")
broken_counts["pcb"]["highLowVoltageLayerSkippedPairs"] = 99
broken_result = stackup.validate_detection(
    "same-layer",
    cases,
    broken_counts,
)
assert not broken_result["passed"]
assert any(
    item["name"] == "pcb.highLowVoltageLayerSkippedPairs"
    for item in broken_result["failures"]
)

broken_layers = synthetic_detection("same-layer")
inner4 = next(
    item for item in cases["sameLayer"] if item["layerId"] == 18
)
for item in broken_layers["issues"]:
    if item["evidence"]["highVoltageNet"] == inner4["highNet"]:
        item["evidence"]["highVoltageObject"]["layer"] = "17"
broken_layers_result = stackup.validate_detection(
    "same-layer",
    cases,
    broken_layers,
)
assert not broken_layers_result["passed"]
assert any(
    item["name"] == "same-inner4.highLayer"
    for item in broken_layers_result["failures"]
)

broken_policy = synthetic_detection("same-layer")
broken_policy["issues"][0]["policy"]["level"] = "warn"
broken_policy_result = stackup.validate_detection(
    "same-layer",
    cases,
    broken_policy,
)
assert not broken_policy_result["passed"]
assert any(
    item["name"].endswith(".policyLevel")
    for item in broken_policy_result["failures"]
)


# Markdown and runner contracts.
report = {
    "generatedAt": "2026-12-18 00:00:00",
    "summary": {
        "passed": True,
        "sourceUnchanged": True,
        "sessionClosed": True,
    },
    "stackup": {
        "files": [
            {
                "documents": [
                    {
                        "layerCount": 8,
                        "copperOrder": list(
                            stackup.EXPECTED_COPPER_ORDER
                        ),
                        "dielectricOrder": list(
                            stackup.EXPECTED_DIELECTRIC_ORDER
                        ),
                        "layerPhysCount": 21,
                        "totalThicknessMm": 1.600022,
                    }
                ]
            }
        ]
    },
    "modes": {
        mode: {
            "passed": True,
            "summary": {
                "observed": EXPECTED[mode],
            },
        }
        for mode in ("projected", "same-layer")
    },
    "reportJson": "/tmp/report.json",
    "outputDir": "/tmp/out",
    "exportedProject": "/tmp/project.eprj3",
}
markdown = stackup.render_markdown(report)
for marker in (
    "# 八层板生成与检测测试报告",
    "projected",
    "same-layer",
    "不设置盲孔/埋孔跨度",
    "不代表安规认证",
):
    assert marker in markdown, marker

args = board_runner.parse_arguments(["demo.eprj3", "--dry-run"])
assert args.project_path == "demo.eprj3"
assert args.dry_run is True
assert args.timeout == 300

with tempfile.TemporaryDirectory() as temp_dir:
    temp = Path(temp_dir)
    source = temp / "source"
    (source / "pcb").mkdir(parents=True)
    (source / "original.eprj3").write_text(
        json.dumps({"name": "original"}, ensure_ascii=False),
        encoding="utf-8",
    )
    (source / "pcb" / "board.bin").write_text(
        "board",
        encoding="utf-8",
    )

    destination = temp / "EDA_FIXER_8Layer"
    exported = Path(
        board_runner.export_project(source, destination)
    )
    assert exported == destination / "EDA_FIXER_8Layer.eprj3"
    assert not (destination / "original.eprj3").exists()
    assert (
        json.loads(exported.read_text(encoding="utf-8"))["name"]
        == "EDA_FIXER_8Layer"
    )
    assert (destination / "pcb" / "board.bin").read_text(
        encoding="utf-8"
    ) == "board"

    try:
        board_runner.export_project(source, destination)
    except FileExistsError:
        pass
    else:
        raise AssertionError("existing export destination was overwritten")

good_post_save = [
    {
        "documents": [
            {
                "layerCount": 8,
                "copperOrder": list(
                    stackup.EXPECTED_COPPER_ORDER
                ),
            }
        ]
    }
]
assert board_runner.stackup_after_save_is_8_layer(
    good_post_save
)
assert not board_runner.stackup_after_save_is_8_layer([])
assert not board_runner.stackup_after_save_is_8_layer(
    [{"documents": [{"layerCount": 4, "copperOrder": [1, 15, 16, 2]}]}]
)

runner_source = (
    SCRIPTS / "eight_layer_board_runner.py"
).read_text(encoding="utf-8")
for marker in (
    "--dry-run",
    "--export-project",
    "source_snapshot",
    "copy_for_reference",
    "patch_epcb2_stackup",
    "wait_for_pcb_document",
    "run_injection",
    "run_detection",
    "validate_detection",
    "stackup_after_save_is_8_layer",
    "export_project",
    '"session"',
    '"close"',
    '"--destroy"',
    "sourceUnchanged",
    "postSaveIsEightLayer",
    "Blind and buried via span metadata",
):
    assert marker in runner_source, marker

print("eight-layer contract tests passed")
