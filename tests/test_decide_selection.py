#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

decide_bin = Path(sys.argv[1])

issue = {
    "code": "DANGLING_WIRE",
    "designator": "",
    "fingerprint": "rule=SHOWDANGLING|wire=e1",
}
decision = {
    "decisionSummary": "悬空导线需要人工确认后删除或保留",
    "recommendedCandidateId": "A",
    "riskRanking": ["A", "B"],
    "candidates": [
        {
            "candidateId": "A",
            "action": "remove_dangling_wire",
            "riskLevel": "medium",
            "confidence": "medium",
            "reason": "这是 DRC 报告的悬空导线",
            "impact": "删除该导线",
        },
        {
            "candidateId": "B",
            "action": "manual_review",
            "riskLevel": "low",
            "confidence": "medium",
            "reason": "先进行人工确认",
            "impact": "不修改设计",
        },
    ],
}

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    issue_path = root / "issue.json"
    decision_path = root / "decision.json"
    issue_path.write_text(json.dumps(issue), encoding="utf-8")
    decision_path.write_text(json.dumps(decision), encoding="utf-8")

    env = os.environ.copy()
    env["EDA_MODELS_FILE"] = str(root / "missing-models.json")

    selected = subprocess.run(
        [
            str(decide_bin),
            "--issue-file", str(issue_path),
            "--decision-file", str(decision_path),
            "--candidate-id", "A",
        ],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert selected.returncode == 0, selected.stderr or selected.stdout
    payload = json.loads(selected.stdout)
    assert payload["mode"] == "selection"
    assert payload["executionAllowed"] is False
    assert payload["manualApprovalRequired"] is True
    assert payload["selectedCandidate"]["action"] == "remove_dangling_wire"

    invalid = json.loads(json.dumps(decision))
    invalid["candidates"][0]["action"] = "connect_pin"
    decision_path.write_text(json.dumps(invalid), encoding="utf-8")
    rejected = subprocess.run(
        [
            str(decide_bin),
            "--issue-file", str(issue_path),
            "--decision-file", str(decision_path),
            "--candidate-id", "A",
        ],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert rejected.returncode != 0

print("decide selection tests passed")
