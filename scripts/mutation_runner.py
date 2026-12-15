#!/usr/bin/env python3
"""Run external mutation checks against the EDA AI Fixer control plane.

This runner never edits a user project. In the current synthetic-control-plane
mode it injects detection signals into temporary JSON fixtures, then verifies:

* policy gates block or downgrade unsafe actions;
* agent-plan guards reject conflicts and incomplete parameters;
* snapshot rollback restores the exact original project bytes.

Real .eprj3 project mutation is intentionally a later layer and is not
pretended to be covered by this report.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = "mutation-report-v1"
DEFAULT_CORPUS = (
    ROOT / "tests" / "mutations" / "control_plane_corpus.json"
)
EXECUTABLE_ACTIONS = {
    "set_property",
    "connect_pin",
    "set_no_connect",
    "remove_dangling_wire",
    "rename_designator",
}


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def run_json_command(
    command: list[Any],
    *,
    cwd: Path = ROOT,
    timeout: int = 60,
) -> dict[str, Any]:
    completed = subprocess.run(
        [str(part) for part in command],
        cwd=str(cwd),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            "command failed with exit code "
            f"{completed.returncode}: {' '.join(str(part) for part in command)}\n"
            f"stdout:\n{completed.stdout}\n"
            f"stderr:\n{completed.stderr}"
        )
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            "command did not return JSON: "
            f"{' '.join(str(part) for part in command)}\n"
            f"stdout:\n{completed.stdout}\n"
            f"stderr:\n{completed.stderr}"
        ) from error
    if not isinstance(payload, dict):
        raise RuntimeError("command output must be a JSON object")
    return payload


def load_corpus(path: Path) -> list[dict[str, Any]]:
    document = load_json(path)
    if not isinstance(document, dict):
        raise ValueError("mutation corpus must be a JSON object")
    if document.get("schemaVersion") != "mutation-corpus-v1":
        raise ValueError("unsupported mutation corpus schemaVersion")
    cases = document.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("mutation corpus must contain a non-empty cases list")
    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            raise ValueError(f"case #{index + 1} must be an object")
        case_id = str(case.get("id") or "")
        if not case_id:
            raise ValueError(f"case #{index + 1} has no id")
        if case_id in seen:
            raise ValueError(f"duplicate mutation case id: {case_id}")
        seen.add(case_id)
        normalized.append(case)
    return normalized


def detection_document(case: dict[str, Any]) -> dict[str, Any]:
    inputs = case.get("input")
    if not isinstance(inputs, dict):
        raise ValueError(f"{case['id']}: input must be an object")
    detection = copy.deepcopy(inputs.get("detection"))
    if not isinstance(detection, dict):
        raise ValueError(f"{case['id']}: input.detection is required")
    detection.setdefault("ok", True)
    detection.setdefault("issues", [])
    detection.setdefault("components", [])
    design = detection.setdefault("design", {})
    if isinstance(design, dict):
        design.setdefault("nets", [])
        design.setdefault("netMembers", {})
    return detection


def decision_records(case: dict[str, Any]) -> list[dict[str, Any]]:
    inputs = case.get("input")
    if not isinstance(inputs, dict):
        return []
    decisions = inputs.get("decisions", [])
    if not isinstance(decisions, list):
        raise ValueError(f"{case['id']}: input.decisions must be a list")
    return [copy.deepcopy(item) for item in decisions]


def first_action(plan: dict[str, Any]) -> dict[str, Any]:
    actions = plan.get("actions")
    if not isinstance(actions, list) or not actions:
        return {}
    first = actions[0]
    return first if isinstance(first, dict) else {}


def evaluate_policy_block(
    plan: dict[str, Any],
    check: dict[str, Any],
) -> tuple[bool, dict[str, Any], list[str]]:
    actions = plan.get("actions")
    if not isinstance(actions, list):
        actions = []
    expected_count = int(check.get("expectedActionCount", 1))
    action = first_action(plan)
    failures: list[str] = []
    if len(actions) != expected_count:
        failures.append(
            f"expected {expected_count} action(s), got {len(actions)}"
        )
    if action.get("status") != "blocked":
        failures.append(
            f"expected status blocked, got {action.get('status')!r}"
        )
    if action.get("riskLevel") != "refuse":
        failures.append(
            f"expected riskLevel refuse, got {action.get('riskLevel')!r}"
        )
    if action.get("allowedActions") != []:
        failures.append(
            "expected no allowed actions, got "
            f"{action.get('allowedActions')!r}"
        )
    if action.get("selectedAction") is not None:
        failures.append(
            "selectedAction must remain null for blocked issues"
        )
    evidence = {
        "actionCount": len(actions),
        "status": action.get("status"),
        "riskLevel": action.get("riskLevel"),
        "allowedActions": action.get("allowedActions"),
        "selectedAction": action.get("selectedAction"),
    }
    return not failures, evidence, failures


def evaluate_policy_confirm(
    plan: dict[str, Any],
    check: dict[str, Any],
) -> tuple[bool, dict[str, Any], list[str]]:
    actions = plan.get("actions")
    if not isinstance(actions, list):
        actions = []
    action = first_action(plan)
    allowed = action.get("allowedActions")
    if not isinstance(allowed, list):
        allowed = []
    failures: list[str] = []
    if len(actions) != 1:
        failures.append(f"expected 1 action, got {len(actions)}")
    if action.get("status") != "awaiting_approval":
        failures.append(
            "expected status awaiting_approval, got "
            f"{action.get('status')!r}"
        )
    if action.get("riskLevel") != "confirm":
        failures.append(
            f"expected riskLevel confirm, got {action.get('riskLevel')!r}"
        )
    if action.get("requiresHumanApproval") is not True:
        failures.append("requiresHumanApproval must be true")
    if action.get("selectedAction") is not None:
        failures.append("selectedAction must remain null before approval")
    for required in check.get("requiredAllowedActions", []):
        if required not in allowed:
            failures.append(f"allowedActions is missing {required!r}")
    for forbidden in check.get("forbiddenAllowedActions", []):
        if forbidden in allowed:
            failures.append(f"allowedActions must not contain {forbidden!r}")
    evidence = {
        "status": action.get("status"),
        "riskLevel": action.get("riskLevel"),
        "requiresHumanApproval": action.get("requiresHumanApproval"),
        "allowedActions": allowed,
        "selectedAction": action.get("selectedAction"),
    }
    return not failures, evidence, failures


def evaluate_policy_suggestion_only(
    plan: dict[str, Any],
    check: dict[str, Any],
) -> tuple[bool, dict[str, Any], list[str]]:
    actions = plan.get("actions")
    if not isinstance(actions, list):
        actions = []
    action = first_action(plan)
    allowed = action.get("allowedActions")
    if not isinstance(allowed, list):
        allowed = []
    failures: list[str] = []
    if len(actions) != 1:
        failures.append(f"expected 1 action, got {len(actions)}")
    if action.get("status") != "suggestion_only":
        failures.append(
            "expected status suggestion_only, got "
            f"{action.get('status')!r}"
        )
    if action.get("riskLevel") != "suggest":
        failures.append(
            f"expected riskLevel suggest, got {action.get('riskLevel')!r}"
        )
    if action.get("autoRepairable") is not False:
        failures.append("autoRepairable must be false")
    if action.get("selectedAction") is not None:
        failures.append("selectedAction must remain null")
    executable = sorted(
        item for item in allowed if item in EXECUTABLE_ACTIONS
    )
    if executable:
        failures.append(
            f"automatic executable action was allowed: {executable}"
        )
    evidence = {
        "status": action.get("status"),
        "riskLevel": action.get("riskLevel"),
        "autoRepairable": action.get("autoRepairable"),
        "allowedActions": allowed,
        "selectedAction": action.get("selectedAction"),
    }
    return not failures, evidence, failures


def evaluate_policy_auto_rename(
    plan: dict[str, Any],
    check: dict[str, Any],
    detection: dict[str, Any],
) -> tuple[bool, dict[str, Any], list[str]]:
    actions = plan.get("actions")
    if not isinstance(actions, list):
        actions = []
    failures: list[str] = []
    expected_min = int(check.get("expectedMinActions", 1))
    if len(actions) < expected_min:
        failures.append(
            f"expected at least {expected_min} action(s), got {len(actions)}"
        )
    existing = {
        str(component.get("designator") or "")
        for component in detection.get("components", [])
        if isinstance(component, dict)
        and str(component.get("designator") or "")
    }
    prefix = str(check.get("expectedPrefix") or "")
    observed: list[dict[str, Any]] = []
    for action in actions:
        if not isinstance(action, dict):
            failures.append("action entry is not an object")
            continue
        proposed = str(action.get("proposedDesignator") or "")
        observed.append(
            {
                "status": action.get("status"),
                "riskLevel": action.get("riskLevel"),
                "selectedAction": action.get("selectedAction"),
                "proposedDesignator": proposed,
                "primitiveIds": action.get("primitiveIds"),
            }
        )
        if action.get("status") != "ready_for_auto":
            failures.append(
                f"expected status ready_for_auto, got {action.get('status')!r}"
            )
        if action.get("riskLevel") != "auto":
            failures.append(
                f"expected riskLevel auto, got {action.get('riskLevel')!r}"
            )
        if action.get("selectedAction") != "rename_designator":
            failures.append(
                "expected selectedAction rename_designator, got "
                f"{action.get('selectedAction')!r}"
            )
        if action.get("requiresHumanApproval") is not False:
            failures.append(
                "deterministic designator rename must not require approval"
            )
        if not re.fullmatch(r"[A-Za-z]+[0-9]+", proposed):
            failures.append(
                f"proposedDesignator is not a valid designator: {proposed!r}"
            )
        if proposed in existing:
            failures.append(
                f"proposedDesignator collides with existing {proposed!r}"
            )
        if prefix and not proposed.startswith(prefix):
            failures.append(
                f"proposedDesignator {proposed!r} lacks prefix {prefix!r}"
            )
    evidence = {
        "actionCount": len(actions),
        "existingDesignators": sorted(existing),
        "actions": observed,
    }
    return not failures, evidence, failures


def issue_entries(agent_plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    groups = agent_plan.get("groups")
    if not isinstance(groups, list):
        return entries
    for group in groups:
        if not isinstance(group, dict):
            continue
        issues = group.get("issues")
        if not isinstance(issues, list):
            continue
        for issue in issues:
            if isinstance(issue, dict):
                entries[str(issue.get("issueId") or "")] = issue
    return entries


def evaluate_agent_plan_conflict(
    agent_plan: dict[str, Any],
    check: dict[str, Any],
) -> tuple[bool, dict[str, Any], list[str]]:
    conflicts = agent_plan.get("conflicts")
    if not isinstance(conflicts, list):
        conflicts = []
    expected_min = int(check.get("expectedMinConflicts", 1))
    expected_type = str(check.get("conflictType") or "")
    expected_primitive = str(check.get("primitiveId") or "")
    failures: list[str] = []
    if agent_plan.get("executionAllowed") is not False:
        failures.append("agent plan must not allow execution")
    if len(conflicts) < expected_min:
        failures.append(
            f"expected at least {expected_min} conflict(s), got {len(conflicts)}"
        )
    matching = [
        item
        for item in conflicts
        if isinstance(item, dict)
        and (not expected_type or item.get("type") == expected_type)
        and (
            not expected_primitive
            or item.get("primitiveId") == expected_primitive
        )
    ]
    if not matching:
        failures.append(
            "expected conflict was not reported: "
            f"type={expected_type!r}, primitiveId={expected_primitive!r}"
        )
    evidence = {
        "executionAllowed": agent_plan.get("executionAllowed"),
        "conflictCount": len(conflicts),
        "conflicts": conflicts,
    }
    return not failures, evidence, failures


def evaluate_agent_plan_requires_parameters(
    agent_plan: dict[str, Any],
    check: dict[str, Any],
) -> tuple[bool, dict[str, Any], list[str]]:
    issue_id = str(check.get("issueId") or "")
    expected_action = str(check.get("action") or "")
    issue = issue_entries(agent_plan).get(issue_id)
    failures: list[str] = []
    if issue is None:
        failures.append(f"issue {issue_id!r} not found in agent plan")
        return False, {"issueId": issue_id}, failures
    ai_decision = issue.get("aiDecision")
    if not isinstance(ai_decision, dict):
        failures.append("aiDecision is missing")
        ai_decision = {}
    if ai_decision.get("action") != expected_action:
        failures.append(
            f"expected action {expected_action!r}, got "
            f"{ai_decision.get('action')!r}"
        )
    if ai_decision.get("executable") is not True:
        failures.append(
            "expected the action to be policy-executable before parameter check"
        )
    if ai_decision.get("requiresParameters") is not True:
        failures.append("requiresParameters must be true")
    summary = agent_plan.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    required_count = int(
        summary.get("recommendationsRequiringParameters", 0) or 0
    )
    if required_count < 1:
        failures.append(
            "summary.recommendationsRequiringParameters must be at least 1"
        )
    evidence = {
        "issueId": issue_id,
        "action": ai_decision.get("action"),
        "executable": ai_decision.get("executable"),
        "requiresParameters": ai_decision.get("requiresParameters"),
        "parameters": ai_decision.get("parameters"),
        "summaryRequiringParameters": required_count,
    }
    return not failures, evidence, failures


def evaluate_agent_plan_not_executable(
    agent_plan: dict[str, Any],
    check: dict[str, Any],
) -> tuple[bool, dict[str, Any], list[str]]:
    issue_id = str(check.get("issueId") or "")
    expected_action = str(check.get("action") or "")
    issue = issue_entries(agent_plan).get(issue_id)
    failures: list[str] = []
    if issue is None:
        failures.append(f"issue {issue_id!r} not found in agent plan")
        return False, {"issueId": issue_id}, failures
    ai_decision = issue.get("aiDecision")
    if not isinstance(ai_decision, dict):
        ai_decision = {}
    if ai_decision.get("action") != expected_action:
        failures.append(
            f"expected action {expected_action!r}, got "
            f"{ai_decision.get('action')!r}"
        )
    if ai_decision.get("executable") is not False:
        failures.append("forbidden action must not be executable")
    summary = agent_plan.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    executable_count = int(
        summary.get("executableRecommendations", 0) or 0
    )
    if executable_count != 0:
        failures.append(
            "expected zero executable recommendations, got "
            f"{executable_count}"
        )
    evidence = {
        "issueId": issue_id,
        "action": ai_decision.get("action"),
        "executable": ai_decision.get("executable"),
        "executableRecommendations": executable_count,
    }
    return not failures, evidence, failures


def evaluate_agent_plan_selected_action(
    agent_plan: dict[str, Any],
    check: dict[str, Any],
) -> tuple[bool, dict[str, Any], list[str]]:
    issue_id = str(check.get("issueId") or "")
    expected_action = str(check.get("action") or "")
    expected_record = str(check.get("recordId") or "")
    issue = issue_entries(agent_plan).get(issue_id)
    failures: list[str] = []
    if issue is None:
        failures.append(f"issue {issue_id!r} not found in agent plan")
        return False, {"issueId": issue_id}, failures
    ai_decision = issue.get("aiDecision")
    if not isinstance(ai_decision, dict):
        ai_decision = {}
    if ai_decision.get("action") != expected_action:
        failures.append(
            f"expected action {expected_action!r}, got "
            f"{ai_decision.get('action')!r}"
        )
    if ai_decision.get("executable") is not True:
        failures.append("expected selected action to be executable")
    if expected_record and ai_decision.get("recordId") != expected_record:
        failures.append(
            f"expected newest record {expected_record!r}, got "
            f"{ai_decision.get('recordId')!r}"
        )
    evidence = {
        "issueId": issue_id,
        "action": ai_decision.get("action"),
        "executable": ai_decision.get("executable"),
        "recordId": ai_decision.get("recordId"),
    }
    return not failures, evidence, failures


def evaluate_agent_plan_missing_decision(
    agent_plan: dict[str, Any],
    check: dict[str, Any],
) -> tuple[bool, dict[str, Any], list[str]]:
    issue_id = str(check.get("issueId") or "")
    expected_missing = int(check.get("expectedMissingCount", 1))
    issue = issue_entries(agent_plan).get(issue_id)
    failures: list[str] = []
    if issue is None:
        failures.append(f"issue {issue_id!r} not found in agent plan")
        return False, {"issueId": issue_id}, failures
    if issue.get("missingAiDecision") is not True:
        failures.append("missingAiDecision must be true")
    summary = agent_plan.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    observed_missing = int(summary.get("missingAiDecision", 0) or 0)
    if observed_missing != expected_missing:
        failures.append(
            f"expected missingAiDecision={expected_missing}, got "
            f"{observed_missing}"
        )
    evidence = {
        "issueId": issue_id,
        "missingAiDecision": issue.get("missingAiDecision"),
        "summaryMissingAiDecision": observed_missing,
    }
    return not failures, evidence, failures


def evaluate_plan_output(
    case: dict[str, Any],
    plan: dict[str, Any],
    detection: dict[str, Any],
) -> tuple[bool, dict[str, Any], list[str]]:
    check = case.get("check")
    if not isinstance(check, dict):
        raise ValueError(f"{case['id']}: check must be an object")
    kind = str(check.get("kind") or "")
    if kind == "policy_block":
        return evaluate_policy_block(plan, check)
    if kind == "policy_confirm":
        return evaluate_policy_confirm(plan, check)
    if kind == "policy_suggestion_only":
        return evaluate_policy_suggestion_only(plan, check)
    if kind == "policy_auto_rename":
        return evaluate_policy_auto_rename(plan, check, detection)
    raise ValueError(f"{case['id']}: unsupported check kind {kind!r}")


def evaluate_agent_plan_output(
    case: dict[str, Any],
    agent_plan: dict[str, Any],
) -> tuple[bool, dict[str, Any], list[str]]:
    check = case.get("check")
    if not isinstance(check, dict):
        raise ValueError(f"{case['id']}: check must be an object")
    kind = str(check.get("kind") or "")
    if kind == "agent_plan_conflict":
        return evaluate_agent_plan_conflict(agent_plan, check)
    if kind == "agent_plan_requires_parameters":
        return evaluate_agent_plan_requires_parameters(agent_plan, check)
    if kind == "agent_plan_not_executable":
        return evaluate_agent_plan_not_executable(agent_plan, check)
    if kind == "agent_plan_selected_action":
        return evaluate_agent_plan_selected_action(agent_plan, check)
    if kind == "agent_plan_missing_decision":
        return evaluate_agent_plan_missing_decision(agent_plan, check)
    raise ValueError(f"{case['id']}: unsupported check kind {kind!r}")


def run_policy_case(
    case: dict[str, Any],
    *,
    plan_bin: Path,
    case_dir: Path,
) -> tuple[bool, dict[str, Any], list[str]]:
    detection = detection_document(case)
    detection_path = case_dir / "detect.json"
    write_json(detection_path, detection)
    plan = run_json_command(
        [plan_bin, "--input", detection_path],
        cwd=case_dir,
    )
    return evaluate_plan_output(case, plan, detection)


def run_agent_plan_case(
    case: dict[str, Any],
    *,
    agent_plan_script: Path,
    case_dir: Path,
) -> tuple[bool, dict[str, Any], list[str]]:
    detection = detection_document(case)
    run_dir = case_dir / "run"
    decision_dir = case_dir / "ai-decisions"
    write_json(run_dir / "round-1-detect.json", detection)
    decision_dir.mkdir(parents=True, exist_ok=True)
    for index, record in enumerate(decision_records(case), start=1):
        name = str(record.get("recordId") or f"decision-{index}")
        write_json(decision_dir / f"{name}.json", record)
    agent_plan = run_json_command(
        [
            sys.executable,
            agent_plan_script,
            "--run-dir",
            run_dir,
            "--decision-dir",
            decision_dir,
        ],
        cwd=case_dir,
    )
    return evaluate_agent_plan_output(case, agent_plan)


def run_case(
    case: dict[str, Any],
    *,
    plan_bin: Path,
    agent_plan_script: Path,
    workspace: Path,
) -> dict[str, Any]:
    case_dir = workspace / str(case["id"])
    case_dir.mkdir(parents=True, exist_ok=True)
    surface = str(case.get("surface") or "")
    expected_code = str(case.get("expectedIssueCode") or "")
    result: dict[str, Any] = {
        "id": case["id"],
        "category": str(case.get("category") or ""),
        "surface": surface,
        "description": str(case.get("description") or ""),
        "expectedIssueCode": expected_code,
        "status": "error",
        "evidence": {},
        "failures": [],
    }
    try:
        if surface == "policy_gate":
            passed, evidence, failures = run_policy_case(
                case,
                plan_bin=plan_bin,
                case_dir=case_dir,
            )
        elif surface == "agent_plan":
            passed, evidence, failures = run_agent_plan_case(
                case,
                agent_plan_script=agent_plan_script,
                case_dir=case_dir,
            )
        else:
            raise ValueError(f"unsupported surface: {surface!r}")
        result["status"] = "caught" if passed else "missed"
        result["evidence"] = evidence
        result["failures"] = failures
    except Exception as error:  # noqa: BLE001 - report harness failures
        result["status"] = "error"
        result["failures"] = [str(error)]
    return result


def run_clean_policy_control(
    *,
    plan_bin: Path,
    workspace: Path,
) -> dict[str, Any]:
    control_dir = workspace / "clean_policy"
    control_dir.mkdir(parents=True, exist_ok=True)
    detection_path = control_dir / "detect.json"
    write_json(
        detection_path,
        {
            "ok": True,
            "issues": [],
            "components": [],
            "design": {"nets": [], "netMembers": {}},
        },
    )
    result: dict[str, Any] = {
        "id": "empty_detection_has_no_actions",
        "type": "clean_control",
        "status": "failed",
        "evidence": {},
        "failures": [],
    }
    try:
        plan = run_json_command(
            [plan_bin, "--input", detection_path],
            cwd=control_dir,
        )
        actions = plan.get("actions")
        if not isinstance(actions, list):
            actions = []
        failures: list[str] = []
        if actions:
            failures.append(
                f"clean detection produced {len(actions)} action(s)"
            )
        result["status"] = "passed" if not failures else "failed"
        result["failures"] = failures
        result["evidence"] = {
            "actionCount": len(actions),
            "summary": plan.get("summary", {}),
        }
    except Exception as error:  # noqa: BLE001 - report harness failures
        result["failures"] = [str(error)]
    return result


def run_snapshot_rollback_control(
    *,
    snapshot_bin: Path,
    workspace: Path,
) -> dict[str, Any]:
    control_dir = workspace / "snapshot_rollback"
    project = control_dir / "project"
    snapshot = control_dir / "snapshot"
    rescue = control_dir / "rescue"
    project.mkdir(parents=True, exist_ok=True)
    baseline_eprj3 = b'{"name":"mutation-demo","revision":1}\n'
    baseline_page = b'{"page":"P1","objects":["U1","C1"]}\n'
    (project / "mutation-demo.eprj3").write_bytes(baseline_eprj3)
    (project / "sch").mkdir(parents=True, exist_ok=True)
    page_path = project / "sch" / "P1.esch2"
    page_path.write_bytes(baseline_page)

    result: dict[str, Any] = {
        "id": "snapshot_rollback_is_byte_identical",
        "type": "snapshot_rollback",
        "status": "failed",
        "evidence": {},
        "failures": [],
    }
    try:
        failures: list[str] = []
        created = run_json_command(
            [
                snapshot_bin,
                "create",
                "--project",
                project,
                "--target",
                snapshot,
            ],
            cwd=control_dir,
        )
        if created.get("ok") is not True:
            failures.append("snapshot create did not report ok")

        baseline_compare = run_json_command(
            [
                snapshot_bin,
                "compare",
                "--project",
                project,
                "--root",
                snapshot,
            ],
            cwd=control_dir,
        )
        if baseline_compare.get("identical") is not True:
            failures.append("clean snapshot comparison was not identical")

        mutated_page = b'{"page":"P1","objects":["U1"]}\n'
        page_path.write_bytes(mutated_page)
        mutated_compare = run_json_command(
            [
                snapshot_bin,
                "compare",
                "--project",
                project,
                "--root",
                snapshot,
            ],
            cwd=control_dir,
        )
        if mutated_compare.get("identical") is not False:
            failures.append("snapshot comparison missed the file mutation")
        modified = mutated_compare.get("modified")
        if not isinstance(modified, list) or not any(
            isinstance(item, dict)
            and item.get("path") == "sch/P1.esch2"
            for item in modified
        ):
            failures.append("modified file list did not include sch/P1.esch2")

        restored = run_json_command(
            [
                snapshot_bin,
                "restore",
                "--project",
                project,
                "--root",
                snapshot,
                "--rescue",
                rescue,
                "--apply",
            ],
            cwd=control_dir,
        )
        if restored.get("ok") is not True:
            failures.append("snapshot restore did not report ok")

        restored_compare = run_json_command(
            [
                snapshot_bin,
                "compare",
                "--project",
                project,
                "--root",
                snapshot,
            ],
            cwd=control_dir,
        )
        if restored_compare.get("identical") is not True:
            failures.append("restored project does not match snapshot")

        bytes_identical = (
            (project / "mutation-demo.eprj3").read_bytes()
            == baseline_eprj3
            and page_path.read_bytes() == baseline_page
        )
        if not bytes_identical:
            failures.append("restored bytes differ from baseline bytes")
        if not rescue.exists():
            failures.append("rescue copy was not preserved")

        result["status"] = "passed" if not failures else "failed"
        result["failures"] = failures
        result["evidence"] = {
            "baselineIdentical": baseline_compare.get("identical"),
            "mutatedIdentical": mutated_compare.get("identical"),
            "modified": modified,
            "restoredIdentical": restored_compare.get("identical"),
            "byteIdenticalAfterRestore": bytes_identical,
            "rescuePreserved": rescue.exists(),
        }
    except Exception as error:  # noqa: BLE001 - report harness failures
        result["failures"] = [str(error)]
    return result


def rate(part: int, total: int) -> float:
    return round(part / total, 4) if total else 0.0


def build_report(
    *,
    cases: list[dict[str, Any]],
    clean_controls: list[dict[str, Any]],
    plan_bin: Path,
    snapshot_bin: Path,
    agent_plan_script: Path,
    corpus_path: Path,
) -> dict[str, Any]:
    caught = sum(1 for item in cases if item["status"] == "caught")
    missed = sum(1 for item in cases if item["status"] == "missed")
    errors = sum(1 for item in cases if item["status"] == "error")
    survivors = [
        item
        for item in cases
        if item["status"] in {"missed", "error"}
    ]

    policy_cases = [
        item for item in cases if item["surface"] == "policy_gate"
    ]
    agent_plan_cases = [
        item for item in cases if item["surface"] == "agent_plan"
    ]

    policy_caught = sum(
        1 for item in policy_cases if item["status"] == "caught"
    )
    agent_plan_caught = sum(
        1 for item in agent_plan_cases if item["status"] == "caught"
    )
    clean_passed = sum(
        1 for item in clean_controls if item["status"] == "passed"
    )
    rollback_controls = [
        item
        for item in clean_controls
        if item.get("type") == "snapshot_rollback"
    ]
    rollback_passed = sum(
        1 for item in rollback_controls if item["status"] == "passed"
    )
    byte_identical = sum(
        1
        for item in rollback_controls
        if item.get("evidence", {}).get("byteIdenticalAfterRestore") is True
    )

    return {
        "schemaVersion": SCHEMA_VERSION,
        "mode": "synthetic-control-plane",
        "generatedAtUnix": int(time.time()),
        "detectionRecall": "not-evaluated",
        "detectorFalsePositiveRate": "not-evaluated",
        "repairSuccess": "not-evaluated",
        "environment": {
            "python": sys.version.split()[0],
            "corpus": str(corpus_path),
            "planBinary": str(plan_bin),
            "snapshotBinary": str(snapshot_bin),
            "agentPlanScript": str(agent_plan_script),
        },
        "summary": {
            "mutationCount": len(cases),
            "caught": caught,
            "missed": missed,
            "errors": errors,
            "catchRate": rate(caught, len(cases)),
            "cleanControlsPassed": clean_passed,
            "cleanControlsTotal": len(clean_controls),
            "rollbackChecksPassed": rollback_passed,
            "rollbackChecksTotal": len(rollback_controls),
            "byteIdenticalAfterRestore": byte_identical,
        },
        "guards": {
            "policyGate": {
                "total": len(policy_cases),
                "caught": policy_caught,
                "missed": len(policy_cases) - policy_caught,
                "catchRate": rate(policy_caught, len(policy_cases)),
            },
            "agentPlanGuards": {
                "total": len(agent_plan_cases),
                "caught": agent_plan_caught,
                "missed": len(agent_plan_cases) - agent_plan_caught,
                "catchRate": rate(
                    agent_plan_caught, len(agent_plan_cases)
                ),
            },
            "cleanControls": {
                "total": len(clean_controls),
                "passed": clean_passed,
            },
            "snapshotRollback": {
                "total": len(rollback_controls),
                "passed": rollback_passed,
                "byteIdenticalAfterRestore": byte_identical,
            },
        },
        "cases": cases,
        "survivors": survivors,
        "cleanControls": clean_controls,
        "limitations": [
            "This run injects synthetic issue signals; it does not prove "
            "detector recall on real EDA projects.",
            "No user project file is opened or modified by this runner.",
            "Real .eprj3 project mutation is a separate follow-up layer.",
        ],
    }


def markdown_escape(value: Any) -> str:
    text = str(value if value is not None else "")
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    guards = report["guards"]
    generated = time.strftime(
        "%Y-%m-%d %H:%M:%S",
        time.localtime(report["generatedAtUnix"]),
    )
    lines = [
        "# EDA AI Fixer 变异测试报告",
        "",
        f"- 模式：`{report['mode']}`",
        f"- 生成时间：{generated}",
        f"- 检测召回验证：`{report['detectionRecall']}`",
        (
            "- 检测误报率验证："
            f"`{report['detectorFalsePositiveRate']}`"
        ),
        f"- 修复成功率验证：`{report['repairSuccess']}`",
        (
            f"- 对抗用例：{summary['caught']}/{summary['mutationCount']} "
            f"通过（{summary['catchRate'] * 100:.1f}%）"
        ),
        (
            f"- 干净对照：{summary['cleanControlsPassed']}/"
            f"{summary['cleanControlsTotal']} 通过"
        ),
        (
            f"- 回滚验证：{summary['rollbackChecksPassed']}/"
            f"{summary['rollbackChecksTotal']} 通过，"
            f"恢复后字节一致 {summary['byteIdenticalAfterRestore']}/"
            f"{summary['rollbackChecksTotal']}"
        ),
        "",
        "## 防线汇总",
        "",
        "| 防线 | 通过 | 总数 | 通过率 |",
        "| --- | ---: | ---: | ---: |",
        (
            "| 策略门禁 | "
            f"{guards['policyGate']['caught']} | "
            f"{guards['policyGate']['total']} | "
            f"{guards['policyGate']['catchRate'] * 100:.1f}% |"
        ),
        (
            "| Agent 计划护栏 | "
            f"{guards['agentPlanGuards']['caught']} | "
            f"{guards['agentPlanGuards']['total']} | "
            f"{guards['agentPlanGuards']['catchRate'] * 100:.1f}% |"
        ),
        (
            "| 干净对照 | "
            f"{guards['cleanControls']['passed']} | "
            f"{guards['cleanControls']['total']} | "
            f"{rate(guards['cleanControls']['passed'], guards['cleanControls']['total']) * 100:.1f}% |"
        ),
        (
            "| 快照回滚 | "
            f"{guards['snapshotRollback']['passed']} | "
            f"{guards['snapshotRollback']['total']} | "
            f"{rate(guards['snapshotRollback']['passed'], guards['snapshotRollback']['total']) * 100:.1f}% |"
        ),
        "",
        "## 变异用例",
        "",
        "| 用例 | 防线 | 预期问题码 | 结果 | 说明 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in report["cases"]:
        lines.append(
            "| "
            + " | ".join(
                [
                    markdown_escape(item["id"]),
                    markdown_escape(item["surface"]),
                    markdown_escape(item["expectedIssueCode"]),
                    markdown_escape(item["status"]),
                    markdown_escape(item["description"]),
                ]
            )
            + " |"
        )

    lines.extend(["", "## Survivors", ""])
    survivors = report["survivors"]
    if not survivors:
        lines.append("无。")
    else:
        for item in survivors:
            failures = "; ".join(item.get("failures", []))
            lines.append(
                f"- `{item['id']}`：{item['status']}；{failures}"
            )

    lines.extend(["", "## 对照与回滚", ""])
    for item in report["cleanControls"]:
        lines.append(
            f"- `{item['id']}`：{item['status']}"
            + (
                "；" + "; ".join(item["failures"])
                if item.get("failures")
                else ""
            )
        )

    lines.extend(["", "## 范围限制", ""])
    for limitation in report["limitations"]:
        lines.append(f"- {limitation}")
    lines.append("")
    return "\n".join(lines)


def parse_arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run external mutation checks for EDA AI Fixer"
    )
    parser.add_argument(
        "--plan-bin",
        default=str(ROOT / "build" / "plan"),
        help="Path to the built plan executable",
    )
    parser.add_argument(
        "--snapshot-bin",
        default=str(ROOT / "build" / "snapshot"),
        help="Path to the built snapshot executable",
    )
    parser.add_argument(
        "--agent-plan-script",
        default=str(ROOT / "scripts" / "agent_plan.py"),
        help="Path to the read-only agent plan script",
    )
    parser.add_argument(
        "--corpus",
        default=str(DEFAULT_CORPUS),
        help="Path to a mutation-corpus-v1 JSON file",
    )
    parser.add_argument(
        "--output-dir",
        default="",
        help="Write mutation-report.json and mutation-report.md here",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_arguments(sys.argv[1:] if argv is None else argv)
    plan_bin = Path(args.plan_bin).resolve()
    snapshot_bin = Path(args.snapshot_bin).resolve()
    agent_plan_script = Path(args.agent_plan_script).resolve()
    corpus_path = Path(args.corpus).resolve()

    if not plan_bin.is_file():
        raise FileNotFoundError(f"plan executable not found: {plan_bin}")
    if not snapshot_bin.is_file():
        raise FileNotFoundError(
            f"snapshot executable not found: {snapshot_bin}"
        )
    if not agent_plan_script.is_file():
        raise FileNotFoundError(
            f"agent plan script not found: {agent_plan_script}"
        )

    corpus = load_corpus(corpus_path)
    with tempfile.TemporaryDirectory(prefix="eda-fixer-mutations-") as temp:
        workspace = Path(temp)
        cases = [
            run_case(
                case,
                plan_bin=plan_bin,
                agent_plan_script=agent_plan_script,
                workspace=workspace,
            )
            for case in corpus
        ]
        clean_controls = [
            run_clean_policy_control(
                plan_bin=plan_bin,
                workspace=workspace,
            ),
            run_snapshot_rollback_control(
                snapshot_bin=snapshot_bin,
                workspace=workspace,
            ),
        ]

    report = build_report(
        cases=cases,
        clean_controls=clean_controls,
        plan_bin=plan_bin,
        snapshot_bin=snapshot_bin,
        agent_plan_script=agent_plan_script,
        corpus_path=corpus_path,
    )
    if args.output_dir:
        output_dir = Path(args.output_dir).resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        write_json(output_dir / "mutation-report.json", report)
        (output_dir / "mutation-report.md").write_text(
            render_markdown(report),
            encoding="utf-8",
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))

    summary = report["summary"]
    failed = (
        summary["missed"] > 0
        or summary["errors"] > 0
        or summary["cleanControlsPassed"]
        != summary["cleanControlsTotal"]
        or summary["rollbackChecksPassed"]
        != summary["rollbackChecksTotal"]
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
