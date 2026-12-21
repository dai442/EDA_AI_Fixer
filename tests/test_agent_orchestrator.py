#!/usr/bin/env python3
from __future__ import annotations

import copy
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import agent_orchestrator
import agent_tools
import contracts


DETECT = {
    "summary": {"components": 1, "issues": 1, "drcIssues": 1},
    "design": {"netMembers": {}},
    "components": [
        {
            "designator": "U4",
            "primitiveId": "e12560",
            "componentName": "demo",
            "properties": {"Designator": "U4"},
            "pins": [],
        }
    ],
    "issues": [
        {
            "issueId": "issue-1",
            "code": "PIN_NO_NET_NO_NC",
            "designator": "U4",
            "net": "",
            "fingerprint": "fp-1",
            "primitiveIds": ["e12560-e1"],
            "policy": {
                "level": "confirm",
                "allowedActions": [
                    "connect_pin",
                    "set_no_connect",
                    "manual_review",
                ],
            },
        }
    ],
}

MODEL_CONFIG = {
    "name": "fake-model",
    "provider": "fake-provider",
    "baseUrl": "http://fake.local",
    "model": "fake-model-id",
    "apiKeyEnv": "FAKE_MODEL_KEY",
}


def candidate(evidence_id: str) -> dict:
    return {
        "diagnosis": {
            "outcome": "propose",
            "rootCause": "Pin U4.1 is floating without NC or design intent",
            "evidenceIds": [evidence_id],
            "assumptions": [],
            "uncertainties": ["Confirm pin is not intentionally unused"],
            "confidence": 0.86,
        },
        "actions": [
            {
                "actionId": "action-1",
                "issueId": "issue-1",
                "action": "set_no_connect",
                "targets": [
                    {"kind": "pin", "id": "U4.1", "designator": "U4"}
                ],
                "parameters": {"pin": "1"},
                "policyLevel": "confirm",
                "confidence": 0.86,
                "riskScore": 18,
                "reversible": True,
                "requiresHumanApproval": True,
                "evidenceIds": [evidence_id],
                "assumptions": [],
                "uncertainties": [],
                "verificationExpectation": [
                    "U4.1 is reported as no-connect"
                ],
            }
        ],
    }


def tool_call_response(call_id: str, name: str, arguments) -> dict:
    argument_text = (
        arguments
        if isinstance(arguments, str)
        else json.dumps(arguments, ensure_ascii=False)
    )
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": argument_text,
                            },
                        }
                    ],
                }
            }
        ]
    }


def final_response(value: dict) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": json.dumps(value, ensure_ascii=False),
                }
            }
        ]
    }


class ScriptedTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, url, headers, body):
        self.requests.append(
            {
                "url": url,
                "headers": copy.deepcopy(headers),
                "body": copy.deepcopy(body),
            }
        )
        if not self.responses:
            raise RuntimeError("no scripted response")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


with tempfile.TemporaryDirectory() as temporary:
    models_path = Path(temporary) / "models.json"
    models_path.write_text(
        json.dumps({"models": [MODEL_CONFIG]}),
        encoding="utf-8",
    )
    loaded = agent_orchestrator.load_model_configs(models_path)
    assert loaded[0]["name"] == "fake-model"
    assert agent_orchestrator.select_model(loaded) == loaded[0]


toolbox = agent_tools.AgentToolbox(DETECT)
transport = ScriptedTransport(
    [
        tool_call_response(
            "call-1",
            "get_drc_evidence",
            {"issueId": "issue-1"},
        ),
        final_response(candidate("issue:issue-1")),
    ]
)
orchestrator = agent_orchestrator.AgentOrchestrator(
    toolbox,
    MODEL_CONFIG,
    api_key="secret-key",
    transport=transport,
    max_tool_rounds=4,
)

result = orchestrator.run(
    "Diagnose the floating pin and propose a safe repair.",
    focus_issue_id="issue-1",
)
assert result["ok"] is True, result
assert result["status"] == "completed"
assert result["rounds"] == 2
assert result["knownEvidenceIds"] == ["issue:issue-1"]
assert len(result["toolTrace"]) == 1
assert result["toolTrace"][0]["tool"] == "get_drc_evidence"
assert result["toolTrace"][0]["ok"] is True
assert contracts.validate_model_proposal(result["proposal"]) == []
assert result["proposal"]["executionAllowed"] is False
assert result["proposal"]["requiresHumanApproval"] is True
assert "secret-key" not in json.dumps(result)

assert len(transport.requests) == 2
first_request = transport.requests[0]
second_request = transport.requests[1]
assert first_request["url"] == "http://fake.local/chat/completions"
assert first_request["headers"]["Authorization"] == "Bearer secret-key"
tool_names = {
    item["function"]["name"]
    for item in first_request["body"]["tools"]
}
assert "get_drc_evidence" in tool_names
assert "apply_plan" not in tool_names
assert "approve" not in tool_names
assert second_request["body"]["messages"][-1]["role"] == "tool"
assert second_request["body"]["messages"][-1]["tool_call_id"] == "call-1"


bad_toolbox = agent_tools.AgentToolbox(DETECT)
bad = agent_orchestrator.AgentOrchestrator(
    bad_toolbox,
    MODEL_CONFIG,
    api_key="secret-key",
    transport=ScriptedTransport(
        [final_response(candidate("issue:not-observed"))]
    ),
).run("Propose a repair.")
assert bad["ok"] is False
assert bad["status"] == "error"
assert bad["proposal"]["diagnosis"]["outcome"] == "abstain"
assert bad["proposal"]["executionAllowed"] is False
assert contracts.validate_model_proposal(bad["proposal"]) == []
assert "unobserved evidence" in bad["errors"][0]


malformed_toolbox = agent_tools.AgentToolbox(DETECT)
malformed = agent_orchestrator.AgentOrchestrator(
    malformed_toolbox,
    MODEL_CONFIG,
    api_key="secret-key",
    transport=ScriptedTransport(
        [
            tool_call_response(
                "call-bad",
                "get_drc_evidence",
                "{not-json",
            ),
            final_response(
                {
                    "diagnosis": {
                        "outcome": "abstain",
                        "rootCause": "Tool arguments were malformed",
                        "evidenceIds": [],
                        "assumptions": [],
                        "uncertainties": ["Unable to collect evidence"],
                        "confidence": 0.0,
                    },
                    "actions": [],
                }
            ),
        ]
    ),
).run("Diagnose.")
assert malformed["ok"] is True
assert malformed["status"] == "abstained"
assert malformed["toolTrace"][0]["ok"] is False
assert "invalid tool arguments" in malformed["toolTrace"][0]["error"]


class FailingTransport:
    def __call__(self, url, headers, body):
        raise RuntimeError("network unavailable")


failed = agent_orchestrator.AgentOrchestrator(
    agent_tools.AgentToolbox(DETECT),
    MODEL_CONFIG,
    api_key="secret-key",
    transport=FailingTransport(),
).run("Diagnose.")
assert failed["ok"] is False
assert failed["status"] == "error"
assert failed["proposal"]["diagnosis"]["outcome"] == "abstain"
assert failed["proposal"]["executionAllowed"] is False
assert "network unavailable" in failed["errors"][0]

print("agent orchestrator contract tests passed")
