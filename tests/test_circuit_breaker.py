#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

safe_run_bin = Path(sys.argv[1])

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    run_dir = root / "run"
    run_dir.mkdir()
    project = root / "project"
    project.mkdir()
    snapshot_root = root / "snapshot"
    snapshot_root.mkdir()

    action = {
        "issueId": "issue-1",
        "code": "MISSING_VALUE",
        "selectedAction": "set_property",
        "fingerprint": "fingerprint-1",
        "targetNet": "",
        "property": "Value",
        "propertyValue": "10k",
        "status": "approved",
    }
    plan = {"ok": True, "actions": [action]}
    plan_path = run_dir / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")

    signature = "MISSING_VALUE|set_property|fingerprint-1||Value|10k"
    state = {
        "actionHistory": {
            signature: {
                "consecutiveFailures": 3,
                "failureCount": 3,
                "lastFailureUnix": int(time.time()),
                "circuitBroken": True,
            }
        }
    }
    (run_dir / "run-state.json").write_text(
        json.dumps(state), encoding="utf-8"
    )

    result = subprocess.run([
        str(safe_run_bin),
        "--plan", str(plan_path),
        "--session", "test-session",
        "--project-id", "test-project",
        "--schematic", "Schematic1",
        "--page", "P1",
        "--project-path", str(project),
        "--snapshot-root", str(snapshot_root),
        "--rescue", str(root / "rescue"),
        "--apply",
    ], text=True, capture_output=True, check=False)

    assert result.returncode != 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "circuit_breaker"
    assert payload["failureWindowSeconds"] == 300
    assert payload["failureThreshold"] == 3

print("circuit breaker tests passed")
