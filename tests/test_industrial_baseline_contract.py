#!/usr/bin/env python3
import importlib.util
import json
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "industrial_baseline.py"
SPEC = importlib.util.spec_from_file_location("industrial_baseline", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


example = json.loads(
    (ROOT / "validation" / "projects.example.json").read_text(encoding="utf-8")
)
assert example["schemaVersion"] == 1
assert isinstance(example["projects"], list) and example["projects"]

with tempfile.TemporaryDirectory() as temp_dir:
    root = Path(temp_dir)
    project = root / "board.epro2"
    project.write_bytes(b"demo")

    manifest = root / "manifest.json"
    manifest.write_text(
        json.dumps({
            "schemaVersion": 1,
            "projects": [{
                "id": "board-a",
                "project": str(project),
                "category": ["power", "multi-pcb"],
            }],
        }),
        encoding="utf-8",
    )
    entries = MODULE.load_manifest(manifest)
    assert len(entries) == 1
    assert entries[0]["id"] == "board-a"

    results_root = root / "results"
    pending = MODULE.collect_project(entries[0], results_root)
    assert pending["status"] == "pending"
    assert pending["metrics"] is None

    pending_out = MODULE.write_outputs(
        manifest,
        [pending],
        root / "pending-out",
    )
    assert pending_out["summary"]["measuredCount"] == 0
    assert pending_out["summary"]["metricsAggregate"] is None
    assert "No metrics were inferred" in Path(
        pending_out["markdownPath"]
    ).read_text(encoding="utf-8")

    report_dir = results_root / "projects" / "board-a"
    report_dir.mkdir(parents=True)
    (report_dir / "safety-reference-report.json").write_text(
        json.dumps({
            "summary": {
                "passed": True,
                "sourceUnchanged": True,
                "sessionClosed": True,
                "visualEvidenceCaptured": True,
            },
            "modes": {
                "projected": {
                    "passed": True,
                    "observed": {
                        "violatingPairs": 8,
                        "overlappingPairs": 1,
                        "layerSkippedPairs": 0,
                        "diagnostics": 3,
                        "unsupportedObjects": 0,
                    },
                },
                "same-layer": {
                    "passed": True,
                    "observed": {
                        "violatingPairs": 7,
                        "overlappingPairs": 0,
                        "layerSkippedPairs": 1,
                        "diagnostics": 3,
                        "unsupportedObjects": 0,
                    },
                },
            },
        }),
        encoding="utf-8",
    )

    measured = MODULE.collect_project(entries[0], results_root)
    assert measured["status"] == "measured"
    assert measured["metrics"]["passed"] is True
    assert measured["metrics"]["sourceUnchanged"] is True
    assert measured["metrics"]["modes"]["projected"]["violatingPairs"] == 8
    assert measured["metrics"]["modes"]["same-layer"]["layerSkippedPairs"] == 1

    measured_out = MODULE.write_outputs(
        manifest,
        [measured],
        root / "measured-out",
    )
    summary = measured_out["summary"]
    assert summary["measuredCount"] == 1
    assert summary["pendingCount"] == 0
    assert summary["metricsAggregate"]["allPassed"] is True
    assert summary["metricsAggregate"]["sourceUnchangedAll"] is True
    assert summary["metricsAggregate"]["sessionClosedAll"] is True

    written = json.loads(
        Path(measured_out["jsonPath"]).read_text(encoding="utf-8")
    )
    assert written["results"][0]["id"] == "board-a"

    snapshot = MODULE.write_snapshot(
        manifest,
        [measured],
        root / "snapshot-out",
    )
    assert snapshot["summary"]["pathRedacted"] is True
    assert "manifest" not in snapshot["summary"]
    assert "project" not in snapshot["summary"]["results"][0]
    snapshot_json = Path(snapshot["jsonPath"]).read_text(encoding="utf-8")
    snapshot_md = Path(snapshot["markdownPath"]).read_text(encoding="utf-8")
    assert str(root) not in snapshot_json
    assert str(root) not in snapshot_md
    assert str(manifest) not in snapshot_json
    assert "board-a" in snapshot_json

    duplicate = root / "duplicate.json"
    duplicate.write_text(
        json.dumps({
            "schemaVersion": 1,
            "projects": [
                {"id": "same", "project": str(project)},
                {"id": "same", "project": str(project)},
            ],
        }),
        encoding="utf-8",
    )
    try:
        MODULE.load_manifest(duplicate)
    except ValueError:
        pass
    else:
        raise AssertionError("duplicate project ids must be rejected")

source = SCRIPT.read_text(encoding="utf-8")
assert "subprocess.Popen(" in source
assert "select.select(" in source

script_source = SCRIPT.read_text(encoding="utf-8")
assert "def sanitize_summary(" in script_source
assert "--snapshot-dir" in script_source

print("industrial baseline contract tests passed")
