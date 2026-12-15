#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
from pathlib import Path


root = Path(__file__).resolve().parents[1]
script = root / "scripts" / "agent_context.py"

with tempfile.TemporaryDirectory() as temporary:
    temp = Path(temporary)
    run_dir = temp / "run"
    run_dir.mkdir()
    history_dir = temp / "ai-decisions"
    history_dir.mkdir()

    detect = {
        "summary": {
            "components": 2,
            "issues": 4,
            "drcIssues": 2,
            "designDiagnostics": 2,
        },
        "design": {
            "powerNets": ["3V3"],
            "groundNets": ["GND"],
            "netMembers": {
                "SDA": [
                    {
                        "designator": "U4",
                        "componentName": "esp32 pico d4",
                        "pinNumber": "15",
                        "pinType": "in",
                    },
                    {
                        "designator": "R1",
                        "componentName": "10k",
                        "pinNumber": "1",
                        "pinType": "in",
                    },
                ]
            },
        },
        "components": [
            {
                "designator": "U4",
                "primitiveId": "e12560",
                "componentName": "esp32 pico d4",
                "value": "",
                "detailOk": True,
                "properties": {
                    "Designator": "U4",
                    "Name": "esp32 pico d4",
                    "Manufacturer Part": "ESP32-PICO-D4",
                    "Description": "WiFi MCU",
                    "Unique ID": "gge8",
                },
                "availableComponents": {"huge": "map", "not": "needed"},
                "pins": [
                    {
                        "pinId": "e12560-e139",
                        "pinNumber": "15",
                        "pinType": "IN",
                        "noConnected": False,
                        "x": 1305,
                        "y": -325,
                    },
                    {
                        "pinId": "e12560-e47",
                        "pinNumber": "38",
                        "pinType": "IN",
                        "noConnected": True,
                        "x": 1100,
                        "y": -400,
                    },
                ],
            },
            {
                "designator": "R1",
                "primitiveId": "e200",
                "componentName": "10k",
                "value": "10k",
                "properties": {"Designator": "R1", "Value": "10k"},
                "pins": [],
            },
        ],
        "issues": [
            {
                "issueId": "issue-8",
                "code": "PIN_NO_NET_NO_NC",
                "designator": "U4",
                "net": "",
                "fingerprint": "focus-fingerprint",
                "primitiveIds": ["e12560-e139"],
            },
            {
                "issueId": "issue-9",
                "code": "FLOATING_PIN",
                "designator": "U4",
                "net": "",
                "fingerprint": "related-component",
                "primitiveIds": ["e12560-e47"],
            },
            {
                "issueId": "issue-10",
                "code": "PULL_DIRECTION_CONFLICT",
                "designator": "R1",
                "net": "SDA",
                "fingerprint": "related-net",
                "primitiveIds": ["e200-e1"],
            },
            {
                "issueId": "issue-11",
                "code": "OVERLAPPIN",
                "designator": "R2",
                "net": "",
                "fingerprint": "unrelated",
                "primitiveIds": ["e999"],
            },
        ],
    }
    context = {
        "projectPath": "/tmp/demo.epro2",
        "projectId": "pid-1",
        "schematicName": "Main",
        "pageName": "Sheet_1",
        "available": [
            {"name": "Main", "pages": [{"name": "Sheet_1"}]}
        ],
    }
    focus = {
        "issueId": "issue-8",
        "code": "PIN_NO_NET_NO_NC",
        "designator": "U4",
        "net": "",
        "fingerprint": "focus-fingerprint",
        "primitiveIds": ["e12560-e139"],
        "evidence": {
            "designator": "U4",
            "pinNumber": "15",
            "pinType": "IN",
            "net": "",
        },
    }

    (run_dir / "round-1-detect.json").write_text(
        json.dumps(detect, ensure_ascii=False), encoding="utf-8"
    )
    (run_dir / "context.json").write_text(
        json.dumps(context, ensure_ascii=False), encoding="utf-8"
    )
    issue_path = temp / "issue.json"
    issue_path.write_text(
        json.dumps(focus, ensure_ascii=False), encoding="utf-8"
    )

    (history_dir / "decision-old.json").write_text(
        json.dumps(
            {
                "recordId": "old",
                "createdAtUnix": 1,
                "issue": {
                    "code": "PIN_NO_NET_NO_NC",
                    "designator": "U4",
                    "fingerprint": "other",
                },
                "selectedCandidateId": "B",
                "status": "recorded_only",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (history_dir / "decision-exact.json").write_text(
        json.dumps(
            {
                "recordId": "exact",
                "createdAtUnix": 2,
                "issue": {
                    "code": "PIN_NO_NET_NO_NC",
                    "designator": "U4",
                    "fingerprint": "focus-fingerprint",
                },
                "selectedCandidate": {"action": "set_no_connect"},
                "selectedCandidateId": "B",
                "status": "applied_and_verified",
                "executionPerformed": True,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (history_dir / "decision-suggested.json").write_text(
        json.dumps(
            {
                "recordId": "suggested",
                "createdAtUnix": 3,
                "issue": {
                    "code": "PIN_NO_NET_NO_NC",
                    "designator": "U4",
                    "fingerprint": "focus-fingerprint",
                },
                "selectedCandidate": {"action": "manual_review"},
                "status": "suggested",
                "executionPerformed": False,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--run-dir",
            str(run_dir),
            "--issue-file",
            str(issue_path),
            "--history-dir",
            str(history_dir),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    pack = json.loads(result.stdout)

    assert pack["schemaVersion"] == "agent-context-v1"
    assert pack["project"]["projectId"] == "pid-1"
    assert pack["focusIssue"]["fingerprint"] == "focus-fingerprint"
    assert pack["componentContext"]["designator"] == "U4"
    assert "availableComponents" not in pack["componentContext"]
    assert pack["componentContext"]["pinCount"] == 2
    target_pin = next(
        pin
        for pin in pack["componentContext"]["pins"]
        if pin["pinNumber"] == "15"
    )
    assert target_pin["connectedNets"] == ["SDA"]
    assert pack["netContext"]["net"] == "SDA"
    assert pack["netContext"]["source"] == "netlist"
    assert pack["netContext"]["memberCount"] == 2
    assert pack["netContext"]["focusPin"]["connectedNets"] == ["SDA"]
    assert pack["netContext"]["neighborComponents"][0][
        "designator"
    ] == "R1"
    assert pack["similarHistory"][0]["recordId"] == "exact"
    assert all(
        item["recordId"] != "suggested"
        for item in pack["similarHistory"]
    )
    related_ids = {item["issueId"] for item in pack["relatedIssues"]}
    assert "issue-9" in related_ids
    assert "issue-10" in related_ids
    assert "issue-11" not in related_ids

print("agent context tests passed")
