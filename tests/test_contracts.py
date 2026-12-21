#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import contracts


for name, filename in contracts.SCHEMA_FILES.items():
    schema = json.loads(
        (contracts.CONTRACTS_DIR / filename).read_text(encoding="utf-8")
    )
    assert schema["$schema"].startswith("https://json-schema.org/")
    assert schema["type"] == "object"
    assert schema["title"]
    assert contracts.load_schema(name) == schema


evidence = {
    "schemaVersion": "evidence-v1",
    "evidenceId": "ev-1",
    "source": "drc",
    "kind": "native_drc",
    "summary": "Pin U4.1 is reported as floating",
    "observedAtUnix": 123,
    "immutable": True,
    "targetRefs": [
        {"kind": "pin", "id": "U4.1", "designator": "U4"}
    ],
    "metadata": {},
}
assert contracts.validate_evidence(evidence) == []

capability = {
    "schemaVersion": "capability-status-v1",
    "capabilityId": "high_low_voltage_clearance",
    "status": "available",
    "missingInputs": [],
    "impact": [],
    "autoApprovalAllowed": True,
    "remediation": [],
    "evidenceScope": ["pcb"],
}
assert contracts.validate_capability_status(capability) == []

action = {
    "actionId": "action-1",
    "issueId": "issue-1",
    "action": "set_no_connect",
    "targets": [
        {"kind": "pin", "id": "U4.1", "designator": "U4"}
    ],
    "parameters": {"pin": "1"},
    "policyLevel": "confirm",
    "confidence": 0.9,
    "riskScore": 18,
    "reversible": True,
    "requiresHumanApproval": True,
    "evidenceIds": ["ev-1"],
    "assumptions": [],
    "uncertainties": [],
    "verificationExpectation": ["U4.1 is marked NC"],
}
assert contracts.validate_plan_action(action) == []

plan = {
    "schemaVersion": "plan-v1",
    "planId": "plan-1",
    "createdAtUnix": 123,
    "source": {"kind": "agent", "id": "agent-1"},
    "mode": "read-only",
    "executionAllowed": False,
    "status": "proposed",
    "evidence": [evidence],
    "capabilities": [capability],
    "actions": [action],
    "conflicts": [],
    "notes": ["Read-only AI plan"],
}
assert contracts.validate_plan(plan) == []

proposal = {
    "schemaVersion": "model-proposal-v1",
    "proposalId": "proposal-1",
    "provider": "test-provider",
    "model": "test-model",
    "createdAtUnix": 123,
    "diagnosis": {
        "outcome": "propose",
        "rootCause": "Floating pin without design intent",
        "evidenceIds": ["ev-1"],
        "assumptions": [],
        "uncertainties": ["Pin may be intentionally unused"],
        "confidence": 0.82,
    },
    "actions": [action],
    "executionAllowed": False,
    "requiresHumanApproval": True,
}
assert contracts.validate_model_proposal(proposal) == []

invalid_plan = dict(plan)
invalid_plan["executionAllowed"] = True
assert any(
    "executionAllowed" in error
    for error in contracts.validate_plan(invalid_plan)
)

invalid_action = dict(action)
invalid_action["action"] = "delete_project"
assert any(
    "unsupported action" in error
    for error in contracts.validate_plan_action(invalid_action)
)

missing_evidence_action = dict(action)
missing_evidence_action["evidenceIds"] = []
assert any(
    "requires evidence" in error
    for error in contracts.validate_plan_action(
        missing_evidence_action
    )
)

invalid_capability = dict(capability)
invalid_capability["status"] = "data_missing"
invalid_capability["autoApprovalAllowed"] = True
assert any(
    "must be false" in error
    for error in contracts.validate_capability_status(invalid_capability)
)

invalid_confidence = dict(action)
invalid_confidence["confidence"] = 1.5
assert any(
    "confidence" in error
    for error in contracts.validate_plan_action(invalid_confidence)
)

invalid_proposal = dict(proposal)
invalid_proposal["actions"] = []
assert any(
    "requires at least one action" in error
    for error in contracts.validate_model_proposal(invalid_proposal)
)


tool_catalog = contracts.load_agent_tools()
assert contracts.validate_contract("agent-tools", tool_catalog) == []
assert tool_catalog["readOnly"] is True
assert all(
    tool["access"] == "read" and tool["mutation"] is False
    for tool in tool_catalog["tools"]
)

print("contract schema tests passed")
