#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
from pathlib import Path


fix_bin = Path(sys.argv[1]).resolve()

with tempfile.TemporaryDirectory() as temp:
    runs_root = Path(temp) / "runs"
    run_dir = runs_root / "run-1"
    run_dir.mkdir(parents=True)
    (run_dir / "run-state.json").write_text(
        json.dumps({
            "ok": True,
            "runId": "run-1",
            "status": "rolled_back",
            "detectArtifact": "round-1-detect.json",
        }),
        encoding="utf-8",
    )
    (run_dir / "round-1-detect.json").write_text(
        json.dumps({
            "summary": {"issues": 6, "drcIssues": 0},
            "issues": [
                {"code": "HIGH_LOW_VOLTAGE_CLEARANCE"},
                {"code": "HIGH_LOW_VOLTAGE_CLEARANCE"},
                {"code": "VIA_CLEARANCE_CONFLICT"},
                {"code": "VIA_PLANE_CLEARANCE_CONFLICT"},
                {"code": "COPPER_BOARD_EDGE_CLEARANCE"},
                {"code": "COPPER_BOARD_EDGE_CLEARANCE"},
            ],
            "pcb": {
                "highLowVoltageEnabled": True,
                "highLowVoltageDiagnostics": 2,
                "highLowVoltageViolatingPairs": 5,
                "highLowVoltageOverlappingPairs": 1,
                "highLowVoltageUnsupportedObjects": 1,
                "pouredGridFillCount": 2,
                "primitiveFillCount": 3,
                "primitiveFillUnsupportedCount": 1,
                "boardEdgeDiagnostics": 2,
            },
        }),
        encoding="utf-8",
    )

    command = [
        str(fix_bin),
        "--metrics",
        "--runs-root",
        str(runs_root),
        "--limit",
        "5",
        "--metrics-format",
        "json",
    ]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    metrics = json.loads(result.stdout)
    assert metrics["runCount"] == 1, metrics
    security = metrics["security"]
    expected = {
        "highLowVoltageEnabledRuns": 1,
        "highLowVoltageDiagnostics": 2,
        "highLowVoltageViolatingPairs": 5,
        "highLowVoltageOverlappingPairs": 1,
        "highLowVoltageUnsupportedObjects": 1,
        "pouredGridFillCount": 2,
        "primitiveFillCount": 3,
        "primitiveFillUnsupportedCount": 1,
        "boardEdgeDiagnostics": 2,
        "viaClearanceDiagnostics": 1,
        "viaPlaneDiagnostics": 1,
    }
    for key, value in expected.items():
        assert security.get(key) == value, (key, security)

    markdown = subprocess.run(
        [
            str(fix_bin),
            "--metrics",
            "--runs-root",
            str(runs_root),
            "--limit",
            "5",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=20,
    )
    assert markdown.returncode == 0, markdown.stderr or markdown.stdout
    assert "## 安全统计" in markdown.stdout
    assert "PrimitiveFill 铜层填充数" in markdown.stdout
    assert (runs_root / "metrics.json").is_file()
    assert (runs_root / "metrics.md").is_file()

print("security metrics tests passed")
