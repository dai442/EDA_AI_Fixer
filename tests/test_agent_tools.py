#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import agent_tools
import contracts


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
            "policy": {
                "level": "confirm",
                "allowedActions": [
                    "connect_pin",
                    "set_no_connect",
                    "manual_review",
                ],
            },
            "evidence": {
                "designator": "U4",
                "pinNumber": "15",
                "pinType": "IN",
                "net": "",
            },
        },
        {
            "issueId": "issue-9",
            "code": "FLOATING_PIN",
            "designator": "U4",
            "net": "",
            "fingerprint": "related-component",
            "primitiveIds": ["e12560-e47"],
            "policy": {
                "level": "confirm",
                "allowedActions": ["set_no_connect", "manual_review"],
            },
        },
        {
            "issueId": "issue-10",
            "code": "PULL_DIRECTION_CONFLICT",
            "designator": "R1",
            "net": "SDA",
            "fingerprint": "related-net",
            "primitiveIds": ["e200-e1"],
            "policy": {
                "level": "suggest",
                "allowedActions": ["manual_review"],
            },
        },
        {
            "issueId": "issue-11",
            "code": "OVERLAPPIN",
            "designator": "R2",
            "net": "",
            "fingerprint": "unrelated",
            "primitiveIds": ["e999"],
            "policy": {
                "level": "refuse",
                "allowedActions": ["manual_review"],
            },
        },
    ],
}

context = {
    "projectPath": "/tmp/demo.epro2",
    "projectId": "pid-1",
    "schematicName": "Main",
    "pageName": "Sheet_1",
}

rules = {
    "highLowVoltage": {
        "enabled": True,
        "clearanceMm": 2.54,
        "layerMode": "projected",
    }
}

catalog = contracts.load_agent_tools()
assert contracts.validate_contract("agent-tools", catalog) == []
assert catalog["readOnly"] is True
assert all(
    tool["access"] == "read" and tool["mutation"] is False
    for tool in catalog["tools"]
)

with tempfile.TemporaryDirectory() as temporary:
    history_dir = Path(temporary) / "ai-decisions"
    history_dir.mkdir()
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

    toolbox = agent_tools.AgentToolbox(
        detect,
        context=context,
        history_dir=history_dir,
        rules=rules,
    )

    summary = toolbox.execute("project_summary")
    assert summary["ok"] is True
    assert summary["result"]["issueCount"] == 4
    assert summary["result"]["issueCodeCounts"]["PIN_NO_NET_NO_NC"] == 1

    listed = toolbox.execute(
        "list_issues",
        {"designator": "U4"},
    )
    assert listed["ok"] is True
    assert [item["issueId"] for item in listed["result"]["issues"]] == [
        "issue-8",
        "issue-9",
    ]

    issue_result = toolbox.execute(
        "get_issue",
        {"issueId": "issue-8"},
    )
    assert issue_result["ok"] is True
    evidence = issue_result["result"]["evidence"][0]
    assert evidence["schemaVersion"] == "evidence-v1"
    assert contracts.validate_evidence(evidence) == []

    evidence_result = toolbox.execute(
        "get_drc_evidence",
        {"issueId": "issue-10"},
    )
    assert evidence_result["ok"] is True
    assert (
        evidence_result["result"]["evidence"][0]["source"]
        == "drc"
    )

    component = toolbox.execute(
        "inspect_component",
        {"designator": "U4"},
    )
    assert component["ok"] is True
    pins = component["result"]["component"]["pins"]
    pin_15 = next(pin for pin in pins if pin["pinNumber"] == "15")
    assert pin_15["connectedNets"] == ["SDA"]
    assert len(component["result"]["issues"]) == 2

    net_result = toolbox.execute("query_net", {"net": "SDA"})
    assert net_result["ok"] is True
    assert net_result["result"]["memberCount"] == 2
    assert net_result["result"]["issues"][0]["issueId"] == "issue-10"

    related = toolbox.execute(
        "related_issues",
        {"issueId": "issue-8"},
    )
    assert related["ok"] is True
    assert any(
        issue.get("issueId") != "issue-8"
        for issue in related["result"]["issues"]
    )

    history = toolbox.execute(
        "similar_history",
        {"issueId": "issue-8"},
    )
    assert history["ok"] is True
    assert isinstance(history["result"]["history"], list)

    rule_result = toolbox.execute(
        "search_rules",
        {"query": "clearance"},
    )
    assert rule_result["ok"] is True
    assert rule_result["result"]["matches"][0]["path"] == (
        "highLowVoltage.clearanceMm"
    )

    forbidden = toolbox.execute("apply_plan", {})
    assert forbidden["ok"] is False
    assert "unknown or forbidden" in forbidden["error"]

    unexpected = toolbox.execute(
        "project_summary",
        {"mutate": True},
    )
    assert unexpected["ok"] is False
    assert "unexpected arguments" in unexpected["error"]

    names = {
        tool["name"]
        for tool in toolbox.available_tools()
    }
    assert names == {
        "project_summary",
        "list_issues",
        "get_issue",
        "get_drc_evidence",
        "inspect_component",
        "query_net",
        "related_issues",
        "similar_history",
        "search_rules",
    }
    assert all(item["ok"] is False for item in toolbox.trace[-2:])

print("agent read-only tool tests passed")
