#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
from pathlib import Path


plan_bin = Path(sys.argv[1])

detection = {
    "ok": True,
    "components": [
        {"designator": "U1", "componentName": "IC"},
        {"designator": "U2", "componentName": "IC"},
    ],
    "projectDesignators": ["U1", "U2", "U3", "U4"],
    "issues": [
        {
            "issueId": "issue-1",
            "code": "DUPLICATE_DESIGNATOR",
            "designator": "U1",
            "fingerprint": "duplicate-u1",
            "primitiveIds": ["u1", "u2"],
        }
    ],
}

with tempfile.TemporaryDirectory() as temp:
    source = Path(temp) / "detect.json"
    source.write_text(
        json.dumps(detection, ensure_ascii=False),
        encoding="utf-8",
    )
    completed = subprocess.run(
        [str(plan_bin), "--input", str(source)],
        text=True,
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    plan = json.loads(completed.stdout)
    action = plan["actions"][0]
    assert action["status"] == "ready_for_auto", action
    assert action["selectedAction"] == "rename_designator", action
    assert action["proposedDesignator"] == "U5", action

print("plan project designator tests passed")
