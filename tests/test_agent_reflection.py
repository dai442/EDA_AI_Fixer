#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
from pathlib import Path


root = Path(__file__).resolve().parents[1]
script = root / "scripts" / "agent_reflection.py"

with tempfile.TemporaryDirectory() as temporary:
    run_dir = Path(temporary) / "run"
    run_dir.mkdir()

    (run_dir / "run-state.json").write_text(
        json.dumps(
            {
                "runId": "run-1",
                "projectPath": "/tmp/demo.epro2",
                "schematicName": "Main",
                "pageName": "Sheet_1",
                "status": "rolled_back",
                "lastExecutionStatus": "rolled_back",
                "rolledBack": True,
                "recoveryVerified": True,
                "planArtifact": "round-1-plan.json",
                "approvedPlanArtifact": "round-1-approved.json",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (run_dir / "round-1-approved.json").write_text(
        json.dumps(
            {
                "actions": [
                    {
                        "issueId": "issue-1",
                        "code": "PIN_NO_NET_NO_NC",
                        "selectedAction": "set_no_connect",
                        "primitiveIds": ["e1-e2"],
                        "approval": {
                            "selectionSource": "fingerprint:fp-1"
                        },
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (run_dir / "round-1-detect.json").write_text(
        json.dumps(
            {
                "summary": {"issues": 2},
                "issues": [
                    {"code": "PIN_NO_NET_NO_NC"},
                    {"code": "DANGLING_WIRE"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "round-2-detect.json").write_text(
        json.dumps(
            {
                "summary": {"issues": 1},
                "issues": [{"code": "DANGLING_WIRE"}],
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "round-1-execution.json").write_text(
        json.dumps(
            {
                "ok": False,
                "status": "rolled_back",
                "applyResult": {
                    "saved": True,
                    "persisted": {"ok": True},
                    "pinStates": {"e1-e2": True},
                    "updates": [{"issueId": "issue-1", "ok": True}],
                },
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "rollback.json").write_text(
        json.dumps(
            {
                "status": "rolled_back",
                "recoveryVerified": True,
                "compare": {"identical": True},
                "failure": {
                    "stage": "no_persisted_change",
                    "result": {
                        "saved": True,
                        "persisted": {"ok": True},
                        "pinStates": {"e1-e2": True},
                        "updates": [
                            {"issueId": "issue-1", "ok": True}
                        ],
                        "projectArchiveWrite": {
                            "attempted": True,
                            "ok": False,
                            "error": "write failed",
                        },
                        "netlistVerification": {
                            "ok": True,
                            "changed": True,
                            "unexpectedDifferences": [],
                            "missingExpectedChanges": [],
                        },
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--run-dir",
            str(run_dir),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    context = json.loads(result.stdout)
    assert context["schemaVersion"] == (
        "agent-reflection-context-v1"
    )
    assert context["mode"] == "read-only"
    assert context["executionAllowed"] is False
    assert context["failure"]["stage"] == "no_persisted_change"
    assert context["outcome"] == "rolled_back"
    assert context["failure"]["active"] is True
    assert context["failure"]["snapshotIdentical"] is True
    assert context["run"]["recoveryVerified"] is True
    assert context["selectedActions"][0]["selectedAction"] == (
        "set_no_connect"
    )
    assert context["transaction"]["saved"] is True
    assert context["transaction"]["projectArchiveWrite"][
        "ok"
    ] is False
    assert context["detection"]["before"]["issueCount"] == 2
    assert context["detection"]["after"]["issueCount"] == 1

    success_dir = Path(temporary) / "success-run"
    success_dir.mkdir()
    (success_dir / "run-state.json").write_text(
        json.dumps(
            {
                "runId": "success-run",
                "status": "awaiting_approval",
                "lastExecutionStatus": "applied_and_verified",
                "rolledBack": False,
            }
        ),
        encoding="utf-8",
    )
    (success_dir / "round-1-execution.json").write_text(
        json.dumps(
            {
                "ok": True,
                "status": "applied_and_verified",
                "applyResult": {
                    "saved": True,
                    "projectArchiveWrite": {"ok": True},
                },
                "difference": {
                    "identical": False,
                    "added": [],
                    "modified": ["demo.epro2"],
                    "removed": [],
                },
            }
        ),
        encoding="utf-8",
    )
    success_result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--run-dir",
            str(success_dir),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    assert success_result.returncode == 0, (
        success_result.stderr or success_result.stdout
    )
    success_context = json.loads(success_result.stdout)
    assert success_context["outcome"] == "success"
    assert success_context["failure"]["active"] is False
    assert success_context["failure"]["stage"] == "none"
    assert success_context["failure"][
        "snapshotDifferenceExpected"
    ] is True
    assert success_context["comparison"][
        "expectedDifference"
    ] is True

print("agent reflection tests passed")
