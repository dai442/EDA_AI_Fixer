#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
from pathlib import Path


root = Path(__file__).resolve().parents[1]
script = root / "scripts" / "agent_plan.py"

with tempfile.TemporaryDirectory() as temporary:
    temp = Path(temporary)
    run_dir = temp / "run"
    decision_dir = temp / "ai-decisions"
    run_dir.mkdir()
    decision_dir.mkdir()

    detect = {
        "issues": [
            {
                "issueId": "issue-1",
                "code": "PIN_NO_NET_NO_NC",
                "designator": "U4",
                "net": "",
                "fingerprint": "fp-1",
                "primitiveIds": ["e12560-e139"],
                "policy": {
                    "allowedActions": [
                        "connect_pin",
                        "set_no_connect",
                        "manual_review",
                    ],
                    "level": "confirm",
                },
            },
            {
                "issueId": "issue-2",
                "code": "PIN_NO_NET_NO_NC",
                "designator": "U4",
                "net": "",
                "fingerprint": "fp-2",
                "primitiveIds": ["e12560-e103"],
                "policy": {
                    "allowedActions": [
                        "connect_pin",
                        "set_no_connect",
                        "manual_review",
                    ],
                    "level": "confirm",
                },
            },
            {
                "issueId": "issue-3",
                "code": "PCB_ORPHAN_COMPONENT",
                "designator": "R99",
                "net": "",
                "fingerprint": "fp-3",
                "primitiveIds": ["e12560-e139"],
                "policy": {
                    "allowedActions": ["manual_review"],
                    "level": "suggest",
                },
            },
            {
                "issueId": "issue-4",
                "code": "PIN_NO_NET_NO_NC",
                "designator": "U9",
                "net": "",
                "fingerprint": "fp-4",
                "primitiveIds": ["e12560-e139"],
                "policy": {
                    "allowedActions": [
                        "set_no_connect",
                        "manual_review",
                    ],
                    "level": "confirm",
                },
            },
        ]
    }
    (run_dir / "round-1-detect.json").write_text(
        json.dumps(detect, ensure_ascii=False), encoding="utf-8"
    )

    def write_decision(name, issue, action, candidate_id, created):
        record = {
            "recordId": name,
            "createdAtUnix": created,
            "issue": issue,
            "decision": {
                "issueCode": issue["code"],
                "recommendedCandidateId": candidate_id,
                "riskRanking": [candidate_id],
                "candidates": [
                    {
                        "candidateId": candidate_id,
                        "action": action,
                        "riskLevel": "medium",
                        "confidence": "medium",
                        "reason": "test",
                        "impact": "test",
                    }
                ],
            },
            "status": "suggested",
            "executionPerformed": False,
        }
        (decision_dir / f"{name}.json").write_text(
            json.dumps(record, ensure_ascii=False), encoding="utf-8"
        )

    write_decision(
        "old-1",
        {
            "code": "PIN_NO_NET_NO_NC",
            "designator": "U4",
            "fingerprint": "fp-1",
        },
        "manual_review",
        "A",
        1,
    )
    write_decision(
        "new-1",
        {
            "code": "PIN_NO_NET_NO_NC",
            "designator": "U4",
            "fingerprint": "fp-1",
        },
        "set_no_connect",
        "B",
        2,
    )
    # Same primitive target as issue-1 -> conflict after both decisions.
    write_decision(
        "new-3",
        {
            "code": "PCB_ORPHAN_COMPONENT",
            "designator": "R99",
            "fingerprint": "fp-3",
        },
        "manual_review",
        "A",
        3,
    )
    write_decision(
        "new-4",
        {
            "code": "PIN_NO_NET_NO_NC",
            "designator": "U9",
            "fingerprint": "fp-4",
        },
        "set_no_connect",
        "A",
        4,
    )

    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--run-dir",
            str(run_dir),
            "--decision-dir",
            str(decision_dir),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    plan = json.loads(result.stdout)

    assert plan["schemaVersion"] == "agent-plan-v1"
    assert plan["mode"] == "read-only"
    assert plan["executionAllowed"] is False
    assert plan["summary"]["issueCount"] == 4
    assert plan["summary"]["withAiDecision"] == 3
    assert plan["summary"]["missingAiDecision"] == 1
    assert plan["summary"]["executableRecommendations"] == 2, plan["summary"]
    assert plan["summary"]["conflictCount"] == 1

    group = next(
        item for item in plan["groups"]
        if item["groupId"] == "component:U4"
    )
    issue_1 = next(
        issue for issue in group["issues"]
        if issue["issueId"] == "issue-1"
    )
    assert issue_1["aiDecision"]["recordId"] == "new-1"
    assert issue_1["aiDecision"]["action"] == "set_no_connect"
    assert issue_1["aiDecision"]["executable"] is True
    assert "issue-2" in group["missingDecisionIssueIds"]
    assert len(group["recommendations"]) == 1

    assert plan["conflicts"][0]["type"] == "duplicate_primitive_target"
    assert plan["conflicts"][0]["primitiveId"] == "e12560-e139"

    filter_path = temp / "filter.json"
    filter_path.write_text(
        json.dumps(["fp-1", "fp-2"]), encoding="utf-8"
    )
    filtered_result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--run-dir",
            str(run_dir),
            "--decision-dir",
            str(decision_dir),
            "--filter-file",
            str(filter_path),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    assert filtered_result.returncode == 0, (
        filtered_result.stderr or filtered_result.stdout
    )
    filtered_plan = json.loads(filtered_result.stdout)
    assert filtered_plan["summary"]["issueCount"] == 2
    assert filtered_plan["summary"]["groupCount"] == 1
    assert filtered_plan["summary"]["withAiDecision"] == 1
    assert filtered_plan["summary"]["missingAiDecision"] == 1

print("agent plan tests passed")
