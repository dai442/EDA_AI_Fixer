#!/usr/bin/env python3
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTRACTS_DIR = REPO_ROOT / "contracts"

SCHEMA_FILES = {
    "evidence": "evidence.schema.json",
    "capability-status": "capability-status.schema.json",
    "plan-action": "plan-action.schema.json",
    "plan": "plan.schema.json",
    "model-proposal": "model-proposal.schema.json",
}

EXECUTABLE_ACTIONS = frozenset({
    "connect_pin",
    "set_no_connect",
    "set_property",
    "rename_designator",
    "remove_dangling_wire",
})
MANUAL_ACTIONS = frozenset({"manual_review"})
ACTION_TYPES = EXECUTABLE_ACTIONS | MANUAL_ACTIONS
POLICY_LEVELS = frozenset({"auto", "confirm", "suggest", "refuse"})
CAPABILITY_STATUSES = frozenset({
    "available",
    "partial",
    "data_missing",
    "engine_missing",
    "unsupported",
    "not_run",
    "error",
})
EVIDENCE_SOURCES = frozenset({
    "drc",
    "netlist",
    "component",
    "pcb",
    "visual",
    "rule",
    "user",
    "model",
    "history",
    "file",
    "system",
})
TARGET_KINDS = frozenset({
    "issue",
    "component",
    "pin",
    "net",
    "wire",
    "pcb",
    "rule",
    "file",
    "unknown",
})
PLAN_SOURCE_KINDS = frozenset({
    "agent",
    "model",
    "multi_model",
    "rule",
    "human",
})
PLAN_STATUSES = frozenset({"proposed", "recommended", "approved", "rejected"})
MODEL_OUTCOMES = frozenset({"propose", "abstain", "need_more_evidence"})


class ContractError(ValueError):
    pass


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _object(value: Any, path: str, errors: list[str]) -> bool:
    if not isinstance(value, dict):
        errors.append(f"{path}: must be an object")
        return False
    return True


def _allowed_keys(
    value: dict[str, Any],
    allowed: set[str],
    path: str,
    errors: list[str],
) -> None:
    for key in sorted(set(value) - allowed):
        errors.append(f"{path}.{key}: unexpected field")


def _required(
    value: dict[str, Any],
    names: tuple[str, ...],
    path: str,
    errors: list[str],
) -> None:
    for name in names:
        if name not in value:
            errors.append(f"{path}.{name}: required")


def _string_array(
    value: Any,
    path: str,
    errors: list[str],
    *,
    nonempty_items: bool = False,
) -> None:
    if not isinstance(value, list):
        errors.append(f"{path}: must be an array")
        return
    for index, item in enumerate(value):
        if not isinstance(item, str):
            errors.append(f"{path}[{index}]: must be a string")
        elif nonempty_items and not item.strip():
            errors.append(f"{path}[{index}]: must not be empty")


def _validate_target(value: Any, path: str, errors: list[str]) -> None:
    if not _object(value, path, errors):
        return
    _allowed_keys(
        value,
        {"kind", "id", "designator", "metadata"},
        path,
        errors,
    )
    _required(value, ("kind", "id"), path, errors)
    if value.get("kind") not in TARGET_KINDS:
        errors.append(f"{path}.kind: unsupported target kind")
    if not _nonempty_string(value.get("id")):
        errors.append(f"{path}.id: must be a non-empty string")
    designator = value.get("designator")
    if designator is not None and not isinstance(designator, str):
        errors.append(f"{path}.designator: must be string or null")
    if "metadata" in value and not isinstance(value["metadata"], dict):
        errors.append(f"{path}.metadata: must be an object")


def validate_evidence(value: Any) -> list[str]:
    errors: list[str] = []
    if not _object(value, "evidence", errors):
        return errors

    allowed = {
        "schemaVersion",
        "evidenceId",
        "source",
        "kind",
        "summary",
        "observedAtUnix",
        "immutable",
        "targetRefs",
        "assetPath",
        "metadata",
    }
    _allowed_keys(value, allowed, "evidence", errors)
    _required(
        value,
        (
            "schemaVersion",
            "evidenceId",
            "source",
            "kind",
            "summary",
            "observedAtUnix",
            "immutable",
            "targetRefs",
        ),
        "evidence",
        errors,
    )

    if value.get("schemaVersion") != "evidence-v1":
        errors.append("evidence.schemaVersion: must equal evidence-v1")
    if not _nonempty_string(value.get("evidenceId")):
        errors.append("evidence.evidenceId: must be a non-empty string")
    if value.get("source") not in EVIDENCE_SOURCES:
        errors.append("evidence.source: unsupported evidence source")
    if not _nonempty_string(value.get("kind")):
        errors.append("evidence.kind: must be a non-empty string")
    if not _nonempty_string(value.get("summary")):
        errors.append("evidence.summary: must be a non-empty string")

    observed = value.get("observedAtUnix")
    if observed is not None and not _is_int(observed):
        errors.append("evidence.observedAtUnix: must be integer or null")
    if value.get("immutable") is not True:
        errors.append("evidence.immutable: must be true")

    targets = value.get("targetRefs")
    if not isinstance(targets, list):
        errors.append("evidence.targetRefs: must be an array")
    else:
        for index, target in enumerate(targets):
            _validate_target(
                target,
                f"evidence.targetRefs[{index}]",
                errors,
            )

    asset_path = value.get("assetPath")
    if asset_path is not None and not isinstance(asset_path, str):
        errors.append("evidence.assetPath: must be string or null")
    if "metadata" in value and not isinstance(value["metadata"], dict):
        errors.append("evidence.metadata: must be an object")
    return errors


def validate_capability_status(value: Any) -> list[str]:
    errors: list[str] = []
    if not _object(value, "capability", errors):
        return errors

    allowed = {
        "schemaVersion",
        "capabilityId",
        "status",
        "missingInputs",
        "impact",
        "autoApprovalAllowed",
        "remediation",
        "evidenceScope",
        "details",
    }
    _allowed_keys(value, allowed, "capability", errors)
    _required(
        value,
        (
            "schemaVersion",
            "capabilityId",
            "status",
            "missingInputs",
            "impact",
            "autoApprovalAllowed",
            "remediation",
            "evidenceScope",
        ),
        "capability",
        errors,
    )

    if value.get("schemaVersion") != "capability-status-v1":
        errors.append(
            "capability.schemaVersion: must equal capability-status-v1"
        )
    if not _nonempty_string(value.get("capabilityId")):
        errors.append("capability.capabilityId: must be non-empty")

    status = value.get("status")
    if status not in CAPABILITY_STATUSES:
        errors.append("capability.status: unsupported status")

    for field in ("missingInputs", "impact", "remediation", "evidenceScope"):
        _string_array(
            value.get(field),
            f"capability.{field}",
            errors,
            nonempty_items=True,
        )

    allowed_auto = value.get("autoApprovalAllowed")
    if not isinstance(allowed_auto, bool):
        errors.append("capability.autoApprovalAllowed: must be boolean")
    elif status != "available" and allowed_auto:
        errors.append(
            "capability.autoApprovalAllowed: must be false unless status is available"
        )

    if "details" in value and not isinstance(value["details"], dict):
        errors.append("capability.details: must be an object")
    return errors


def validate_plan_action(value: Any) -> list[str]:
    errors: list[str] = []
    if not _object(value, "action", errors):
        return errors

    allowed = {
        "actionId",
        "issueId",
        "action",
        "targets",
        "parameters",
        "policyLevel",
        "confidence",
        "riskScore",
        "reversible",
        "requiresHumanApproval",
        "evidenceIds",
        "assumptions",
        "uncertainties",
        "verificationExpectation",
    }
    _allowed_keys(value, allowed, "action", errors)
    _required(
        value,
        (
            "actionId",
            "issueId",
            "action",
            "targets",
            "parameters",
            "policyLevel",
            "requiresHumanApproval",
            "evidenceIds",
            "assumptions",
            "uncertainties",
            "verificationExpectation",
        ),
        "action",
        errors,
    )

    if not _nonempty_string(value.get("actionId")):
        errors.append("action.actionId: must be non-empty")
    if not _nonempty_string(value.get("issueId")):
        errors.append("action.issueId: must be non-empty")

    action_type = value.get("action")
    if action_type not in ACTION_TYPES:
        errors.append("action.action: unsupported action")

    targets = value.get("targets")
    if not isinstance(targets, list):
        errors.append("action.targets: must be an array")
    else:
        for index, target in enumerate(targets):
            _validate_target(target, f"action.targets[{index}]", errors)

    if action_type in EXECUTABLE_ACTIONS and isinstance(targets, list) and not targets:
        errors.append("action.targets: executable action requires a target")

    if not isinstance(value.get("parameters"), dict):
        errors.append("action.parameters: must be an object")

    policy_level = value.get("policyLevel")
    if policy_level not in POLICY_LEVELS:
        errors.append("action.policyLevel: unsupported policy level")

    confidence = value.get("confidence")
    if confidence is not None:
        if not _is_number(confidence) or not 0 <= float(confidence) <= 1:
            errors.append("action.confidence: must be between 0 and 1")

    risk_score = value.get("riskScore")
    if risk_score is not None:
        if not _is_number(risk_score) or not 0 <= float(risk_score) <= 100:
            errors.append("action.riskScore: must be between 0 and 100")

    reversible = value.get("reversible")
    if reversible is not None and not isinstance(reversible, bool):
        errors.append("action.reversible: must be boolean or null")

    approval = value.get("requiresHumanApproval")
    if not isinstance(approval, bool):
        errors.append("action.requiresHumanApproval: must be boolean")
    elif policy_level in {"confirm", "suggest", "refuse"} and not approval:
        errors.append(
            "action.requiresHumanApproval: must be true for confirm/suggest/refuse"
        )

    evidence_ids = value.get("evidenceIds")
    _string_array(
        evidence_ids,
        "action.evidenceIds",
        errors,
        nonempty_items=True,
    )
    if (
        action_type in EXECUTABLE_ACTIONS
        and isinstance(evidence_ids, list)
        and not evidence_ids
    ):
        errors.append("action.evidenceIds: executable action requires evidence")

    for field in ("assumptions", "uncertainties", "verificationExpectation"):
        _string_array(value.get(field), f"action.{field}", errors)

    return errors


def validate_plan(value: Any) -> list[str]:
    errors: list[str] = []
    if not _object(value, "plan", errors):
        return errors

    allowed = {
        "schemaVersion",
        "planId",
        "createdAtUnix",
        "source",
        "sourceProposalIds",
        "mode",
        "executionAllowed",
        "status",
        "evidence",
        "capabilities",
        "actions",
        "conflicts",
        "notes",
        "metadata",
    }
    _allowed_keys(value, allowed, "plan", errors)
    _required(
        value,
        (
            "schemaVersion",
            "planId",
            "createdAtUnix",
            "source",
            "mode",
            "executionAllowed",
            "status",
            "evidence",
            "capabilities",
            "actions",
            "notes",
        ),
        "plan",
        errors,
    )

    if value.get("schemaVersion") != "plan-v1":
        errors.append("plan.schemaVersion: must equal plan-v1")
    if not _nonempty_string(value.get("planId")):
        errors.append("plan.planId: must be non-empty")
    if not _is_int(value.get("createdAtUnix")):
        errors.append("plan.createdAtUnix: must be integer")

    source = value.get("source")
    if not isinstance(source, dict):
        errors.append("plan.source: must be an object")
    else:
        _allowed_keys(source, {"kind", "id"}, "plan.source", errors)
        _required(source, ("kind", "id"), "plan.source", errors)
        if source.get("kind") not in PLAN_SOURCE_KINDS:
            errors.append("plan.source.kind: unsupported source kind")
        if not _nonempty_string(source.get("id")):
            errors.append("plan.source.id: must be non-empty")

    if "sourceProposalIds" in value:
        _string_array(
            value.get("sourceProposalIds"),
            "plan.sourceProposalIds",
            errors,
            nonempty_items=True,
        )

    if value.get("mode") != "read-only":
        errors.append("plan.mode: must equal read-only")
    if value.get("executionAllowed") is not False:
        errors.append("plan.executionAllowed: must be false")
    if value.get("status") not in PLAN_STATUSES:
        errors.append("plan.status: unsupported plan status")

    evidence_ids: set[str] = set()
    evidence_items = value.get("evidence")
    if not isinstance(evidence_items, list):
        errors.append("plan.evidence: must be an array")
    else:
        for index, item in enumerate(evidence_items):
            for error in validate_evidence(item):
                errors.append(f"plan.evidence[{index}].{error}")
            if isinstance(item, dict) and isinstance(item.get("evidenceId"), str):
                evidence_ids.add(item["evidenceId"])

    capabilities = value.get("capabilities")
    if not isinstance(capabilities, list):
        errors.append("plan.capabilities: must be an array")
    else:
        for index, item in enumerate(capabilities):
            for error in validate_capability_status(item):
                errors.append(f"plan.capabilities[{index}].{error}")

    actions = value.get("actions")
    if not isinstance(actions, list):
        errors.append("plan.actions: must be an array")
    else:
        for index, item in enumerate(actions):
            for error in validate_plan_action(item):
                errors.append(f"plan.actions[{index}].{error}")
            if isinstance(item, dict):
                action_type = item.get("action")
                ids = item.get("evidenceIds")
                if action_type in EXECUTABLE_ACTIONS and isinstance(ids, list):
                    for evidence_id in ids:
                        if (
                            isinstance(evidence_id, str)
                            and evidence_ids
                            and evidence_id not in evidence_ids
                        ):
                            errors.append(
                                f"plan.actions[{index}].evidenceIds: "
                                f"unknown evidence {evidence_id}"
                            )

    _string_array(value.get("notes"), "plan.notes", errors)
    if "conflicts" in value and not isinstance(value["conflicts"], list):
        errors.append("plan.conflicts: must be an array")
    if "metadata" in value and not isinstance(value["metadata"], dict):
        errors.append("plan.metadata: must be an object")
    return errors


def validate_model_proposal(value: Any) -> list[str]:
    errors: list[str] = []
    if not _object(value, "proposal", errors):
        return errors

    allowed = {
        "schemaVersion",
        "proposalId",
        "provider",
        "model",
        "createdAtUnix",
        "diagnosis",
        "actions",
        "executionAllowed",
        "requiresHumanApproval",
        "rawMetadata",
    }
    _allowed_keys(value, allowed, "proposal", errors)
    _required(
        value,
        (
            "schemaVersion",
            "proposalId",
            "provider",
            "model",
            "createdAtUnix",
            "diagnosis",
            "actions",
            "executionAllowed",
            "requiresHumanApproval",
        ),
        "proposal",
        errors,
    )

    if value.get("schemaVersion") != "model-proposal-v1":
        errors.append(
            "proposal.schemaVersion: must equal model-proposal-v1"
        )
    for field in ("proposalId", "provider", "model"):
        if not _nonempty_string(value.get(field)):
            errors.append(f"proposal.{field}: must be non-empty")
    if not _is_int(value.get("createdAtUnix")):
        errors.append("proposal.createdAtUnix: must be integer")

    diagnosis = value.get("diagnosis")
    outcome = None
    if not isinstance(diagnosis, dict):
        errors.append("proposal.diagnosis: must be an object")
    else:
        _allowed_keys(
            diagnosis,
            set(
                (
                    "outcome",
                    "rootCause",
                    "evidenceIds",
                    "assumptions",
                    "uncertainties",
                    "confidence",
                )
            ),
            "proposal.diagnosis",
            errors,
        )
        _required(
            diagnosis,
            (
                "outcome",
                "rootCause",
                "evidenceIds",
                "assumptions",
                "uncertainties",
                "confidence",
            ),
            "proposal.diagnosis",
            errors,
        )
        outcome = diagnosis.get("outcome")
        if outcome not in MODEL_OUTCOMES:
            errors.append("proposal.diagnosis.outcome: unsupported outcome")
        if not _nonempty_string(diagnosis.get("rootCause")):
            errors.append("proposal.diagnosis.rootCause: must be non-empty")
        diagnosis_evidence_ids = diagnosis.get("evidenceIds")
        _string_array(
            diagnosis_evidence_ids,
            "proposal.diagnosis.evidenceIds",
            errors,
            nonempty_items=True,
        )
        if (
            outcome == "propose"
            and isinstance(diagnosis_evidence_ids, list)
            and not diagnosis_evidence_ids
        ):
            errors.append(
                "proposal.diagnosis.evidenceIds: propose outcome requires evidence"
            )
        _string_array(
            diagnosis.get("assumptions"),
            "proposal.diagnosis.assumptions",
            errors,
        )
        _string_array(
            diagnosis.get("uncertainties"),
            "proposal.diagnosis.uncertainties",
            errors,
        )
        confidence = diagnosis.get("confidence")
        if not _is_number(confidence) or not 0 <= float(confidence) <= 1:
            errors.append(
                "proposal.diagnosis.confidence: must be between 0 and 1"
            )

    actions = value.get("actions")
    if not isinstance(actions, list):
        errors.append("proposal.actions: must be an array")
    else:
        for index, action in enumerate(actions):
            for error in validate_plan_action(action):
                errors.append(f"proposal.actions[{index}].{error}")
        if outcome == "propose" and not actions:
            errors.append(
                "proposal.actions: propose outcome requires at least one action"
            )

    if value.get("executionAllowed") is not False:
        errors.append("proposal.executionAllowed: must be false")
    if value.get("requiresHumanApproval") is not True:
        errors.append("proposal.requiresHumanApproval: must be true")
    if "rawMetadata" in value and not isinstance(value["rawMetadata"], dict):
        errors.append("proposal.rawMetadata: must be an object")
    return errors


VALIDATORS = {
    "evidence": validate_evidence,
    "capability-status": validate_capability_status,
    "plan-action": validate_plan_action,
    "plan": validate_plan,
    "model-proposal": validate_model_proposal,
}


def load_schema(name: str) -> dict[str, Any]:
    normalized = name.replace("_", "-")
    filename = SCHEMA_FILES.get(normalized)
    if filename is None:
        raise KeyError(f"unknown contract: {name}")
    return json.loads(
        (CONTRACTS_DIR / filename).read_text(encoding="utf-8")
    )


def validate_contract(name: str, value: Any) -> list[str]:
    normalized = name.replace("_", "-")
    validator = VALIDATORS.get(normalized)
    if validator is None:
        raise KeyError(f"unknown contract: {name}")
    return validator(value)


def assert_valid(name: str, value: Any) -> None:
    errors = validate_contract(name, value)
    if errors:
        raise ContractError("; ".join(errors))

AGENT_TOOLS_FILE = "agent-tools.json"


def load_agent_tools() -> dict[str, Any]:
    return json.loads(
        (CONTRACTS_DIR / AGENT_TOOLS_FILE).read_text(encoding="utf-8")
    )


def validate_tool_catalog(value: Any) -> list[str]:
    errors: list[str] = []
    if not _object(value, "tools", errors):
        return errors

    _allowed_keys(
        value,
        {"schemaVersion", "readOnly", "tools"},
        "tools",
        errors,
    )
    _required(
        value,
        ("schemaVersion", "readOnly", "tools"),
        "tools",
        errors,
    )

    if value.get("schemaVersion") != "agent-tools-v1":
        errors.append("tools.schemaVersion: must equal agent-tools-v1")
    if value.get("readOnly") is not True:
        errors.append("tools.readOnly: must be true")

    tools = value.get("tools")
    if not isinstance(tools, list) or not tools:
        errors.append("tools.tools: must be a non-empty array")
        return errors

    seen: set[str] = set()
    for index, tool in enumerate(tools):
        path = f"tools.tools[{index}]"
        if not _object(tool, path, errors):
            continue
        _allowed_keys(
            tool,
            {"name", "access", "mutation", "description", "parameters"},
            path,
            errors,
        )
        _required(
            tool,
            ("name", "access", "mutation", "description", "parameters"),
            path,
            errors,
        )
        name = tool.get("name")
        if not _nonempty_string(name):
            errors.append(f"{path}.name: must be non-empty")
        elif name in seen:
            errors.append(f"{path}.name: duplicate tool {name}")
        else:
            seen.add(name)

        if tool.get("access") != "read":
            errors.append(f"{path}.access: only read is allowed")
        if tool.get("mutation") is not False:
            errors.append(f"{path}.mutation: must be false")
        if not _nonempty_string(tool.get("description")):
            errors.append(f"{path}.description: must be non-empty")

        parameters = tool.get("parameters")
        if not isinstance(parameters, dict):
            errors.append(f"{path}.parameters: must be an object")
        else:
            if parameters.get("type") != "object":
                errors.append(f"{path}.parameters.type: must equal object")
            if not isinstance(parameters.get("properties"), dict):
                errors.append(
                    f"{path}.parameters.properties: must be an object"
                )
            if parameters.get("additionalProperties") is not False:
                errors.append(
                    f"{path}.parameters.additionalProperties: must be false"
                )

    return errors


VALIDATORS["agent-tools"] = validate_tool_catalog
