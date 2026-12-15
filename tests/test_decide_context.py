#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


decide_bin = Path(sys.argv[1])

issue = {
    "issueId": "issue-1",
    "code": "PIN_NO_NET_NO_NC",
    "designator": "U4",
    "fingerprint": "focus-fingerprint",
    "primitiveIds": ["e12560-e139"],
}
context_pack = {
    "schemaVersion": "agent-context-v1",
    "project": {"path": "/tmp/demo.epro2"},
    "focusIssue": issue,
    "componentContext": {
        "designator": "U4",
        "componentName": "ESP32",
        "pins": [{"pinNumber": "15"}],
    },
    "netContext": {
        "net": "SDA",
        "memberCount": 2,
        "neighborComponentCount": 1,
    },
    "relatedIssues": [{"issueId": "issue-2", "code": "FLOATING_PIN"}],
    "similarHistory": [
        {
            "recordId": "decision-1",
            "selectedAction": "set_no_connect",
        }
    ],
}

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    issue_path = root / "issue.json"
    context_path = root / "context.json"
    models_path = root / "models.json"
    issue_path.write_text(
        json.dumps(issue, ensure_ascii=False), encoding="utf-8"
    )
    context_path.write_text(
        json.dumps(context_pack, ensure_ascii=False), encoding="utf-8"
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

    with_context = subprocess.run(
        [
            str(decide_bin),
            "--issue-file",
            str(issue_path),
            "--context-file",
            str(context_path),
            "--dry-run-request",
        ],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert with_context.returncode == 0, (
        with_context.stderr or with_context.stdout
    )
    payload = json.loads(with_context.stdout)
    assert payload["context"]["used"] is True
    assert payload["context"]["relatedIssueCount"] == 1
    assert payload["context"]["similarHistoryCount"] == 1
    assert payload["context"]["net"] == "SDA"
    assert payload["context"]["netMemberCount"] == 2
    assert payload["context"]["neighborComponentCount"] == 1

    request = payload["request"]
    assert request["model"] == "mock-model"
    messages = request["messages"]
    prompt = messages[1]["content"]
    prompt_json = json.loads(prompt)
    assert prompt_json["agentContext"]["schemaVersion"] == (
        "agent-context-v1"
    )
    assert prompt_json["agentContext"]["componentContext"][
        "designator"
    ] == "U4"
    assert "agentContext" in messages[0]["content"]

    tool_schema = request["tools"][0]["function"]["parameters"]
    properties = tool_schema["properties"]
    assert "evidenceUsed" in properties
    assert "contextGaps" in properties

    without_context = subprocess.run(
        [
            str(decide_bin),
            "--issue-file",
            str(issue_path),
            "--dry-run-request",
        ],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert without_context.returncode == 0, (
        without_context.stderr or without_context.stdout
    )
    no_context_payload = json.loads(without_context.stdout)
    assert no_context_payload["context"]["used"] is False
    no_context_prompt = json.loads(
        no_context_payload["request"]["messages"][1]["content"]
    )
    assert "agentContext" not in no_context_prompt

    null_component_context = dict(context_pack)
    null_component_context["componentContext"] = None
    null_component_path = root / "null-component-context.json"
    null_component_path.write_text(
        json.dumps(null_component_context, ensure_ascii=False),
        encoding="utf-8",
    )
    null_component = subprocess.run(
        [
            str(decide_bin),
            "--issue-file",
            str(issue_path),
            "--context-file",
            str(null_component_path),
            "--dry-run-request",
        ],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert null_component.returncode == 0, (
        null_component.stderr or null_component.stdout
    )
    null_component_payload = json.loads(null_component.stdout)
    assert null_component_payload["context"]["used"] is True
    assert null_component_payload["context"]["componentDesignator"] == ""

print("decide context tests passed")
