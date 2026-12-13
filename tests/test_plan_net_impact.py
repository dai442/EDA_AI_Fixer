#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
from pathlib import Path

plan_bin = Path(sys.argv[1])

detection = {
    "ok": True,
    "issues": [],
    "components": [
        {"designator": "U1", "componentName": "IC"},
        {"designator": "U2", "componentName": "IC"},
        {"designator": "C1", "componentName": "CAP"},
        {"designator": "R1", "componentName": "RES"},
    ],
    "design": {
        "nets": ["3V3", "SIG", "GND"],
        "netMembers": {
            "3V3": [
                {"designator": "U1", "componentName": "IC", "pinNumber": "1", "pinType": "power"},
                {"designator": "C1", "componentName": "CAP", "pinNumber": "1", "pinType": "power"},
                {"designator": "R1", "componentName": "RES", "pinNumber": "1", "pinType": "input"},
            ],
            "SIG": [
                {"designator": "U1", "componentName": "IC", "pinNumber": "2", "pinType": "output"},
                {"designator": "U2", "componentName": "IC", "pinNumber": "2", "pinType": "output"},
                {"designator": "R1", "componentName": "RES", "pinNumber": "2", "pinType": "input"},
            ],
            "GND": [
                {"designator": "U1", "componentName": "IC", "pinNumber": "3", "pinType": "ground"},
                {"designator": "C1", "componentName": "CAP", "pinNumber": "2", "pinType": "ground"},
                {"designator": "U2", "componentName": "IC", "pinNumber": "3", "pinType": "ground"},
            ],
        },
    },
}

with tempfile.TemporaryDirectory() as temp:
    source = Path(temp) / "detect.json"
    source.write_text(json.dumps(detection), encoding="utf-8")
    result = subprocess.run(
        [str(plan_bin), "--input", str(source)],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    plan = json.loads(result.stdout)
    impacts = plan["netImpacts"]

    power = impacts["3V3"]
    assert power["netType"] == "power"
    assert power["severity"] == "high"
    assert power["componentCount"] == 3
    assert power["powerPinCount"] == 2
    assert power["inputPinCount"] == 1

    ground = impacts["GND"]
    assert ground["netType"] == "ground"
    assert ground["severity"] == "high"

    signal = impacts["SIG"]
    assert signal["netType"] == "signal"
    assert signal["severity"] == "high"
    assert signal["outputPinCount"] == 2

print("plan impact tests passed")
