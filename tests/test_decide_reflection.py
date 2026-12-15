#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


decide_bin = Path(sys.argv[1])

reflection_context = {
    "schemaVersion": "agent-reflection-context-v1",
    "mode": "read-only",
    "executionAllowed": False,
    "constraints": {
        "automaticRetryAllowed": False,
        "requiresHumanApproval": True,
        "doNotInventTargets": True,
    },
    "run": {
        "runId": "run-1",
        "status": "rolled_back",
        "lastExecutionStatus": "rolled_back",
    },
    "failure": {
        "stage": "no_persisted_change",
        "rolledBack": True,
        "snapshotIdentical": True,
    },
    "transaction": {
        "saved": True,
        "projectArchiveWrite": {"attempted": True, "ok": False},
    },
}

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    context_path = root / "reflection.json"
    models_path = root / "models.json"
    context_path.write_text(
        json.dumps(reflection_context, ensure_ascii=False),
        encoding="utf-8",
    )
    models_path.write_text(
        json.dumps(
            {
                "models": [
                    {
                        "name": "mock",
                        "baseUrl": "http://127.0.0.1:1",
                        "model": "mock-model",
                        "apiKeyEnv": "MOCK_API_KEY",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["EDA_MODELS_FILE"] = str(models_path)
    env.pop("MOCK_API_KEY", None)

    result = subprocess.run(
        [
            str(decide_bin),
            "--reflection-file",
            str(context_path),
            "--dry-run-request",
        ],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    payload = json.loads(result.stdout)
    assert payload["mode"] == "reflection-dry-run"
    assert payload["reflection"]["failureStage"] == (
        "no_persisted_change"
    )
    assert payload["reflection"]["rolledBack"] is True

    request = payload["request"]
    assert request["model"] == "mock-model"
    tool = request["tools"][0]["function"]
    assert tool["name"] == "diagnose_repair_failure"
    required = tool["parameters"]["required"]
    assert "rootCause" in required
    assert "retryRecommended" in required
    assert "recommendedNextActions" in required
    properties = tool["parameters"]["properties"]
    assert properties["rootCause"]["maxLength"] == 500
    assert properties["evidence"]["maxItems"] == 6
    assert properties["recommendedNextActions"]["maxItems"] == 5

    user_message = json.loads(
        request["messages"][1]["content"]
    )
    assert user_message["reflectionContext"]["failure"]["stage"] == (
        "no_persisted_change"
    )
    assert user_message["constraints"][
        "automaticRetryAllowed"
    ] is False

print("decide reflection tests passed")
