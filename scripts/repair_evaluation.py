#!/usr/bin/env python3
"""Evaluate repair and rollback outcomes on real project copies.

The evaluator reuses the external mutation runner to create isolated
.eprj3/.epro2 copies, then runs the real deterministic chain:

    detect -> plan -> approve (when required) -> safe_run -> detect

It also injects a controlled occupied-designator collision to force a real
safe_run rollback and verifies that the source project never changes.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import eprj3_mutation_runner as mutation  # noqa: E402


ROOT = mutation.ROOT
BUILD = ROOT / "build"
CONTEXT_BIN = BUILD / "context"
PLAN_BIN = BUILD / "plan"
APPROVE_BIN = BUILD / "approve"
SAFE_RUN_BIN = BUILD / "safe_run"
SNAPSHOT_BIN = BUILD / "snapshot"
SCHEMA_VERSION = "project-repair-evaluation-v1"
AUTO_CODES = {
    "DUPLICATE_DESIGNATOR",
    "UNASSIGNED_DESIGNATOR",
    "INVALID_DESIGNATOR",
}


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def run_tool_json(
    command: list[Any],
    *,
    env: dict[str, str] | None = None,
    timeout: int = 600,
    allow_nonzero: bool = False,
) -> tuple[int, dict[str, Any] | None, str, str]:
    completed = subprocess.run(
        [str(part) for part in command],
        cwd=str(ROOT),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        timeout=timeout,
    )
    payload = mutation.parse_json_output(completed.stdout)
    if not allow_nonzero and (
        completed.returncode != 0 or payload is None
    ):
        raise RuntimeError(
            "command failed: "
            f"{' '.join(str(part) for part in command)}\n"
            f"stdout:\n{completed.stdout[-4000:]}\n"
            f"stderr:\n{completed.stderr[-4000:]}"
        )
    return (
        completed.returncode,
        payload,
        completed.stdout,
        completed.stderr,
    )


def open_headless_session(
    cli_path: str,
    index_path: Path,
    timeout: int,
    headless: bool = True,
) -> str:
    arguments = [
        "open",
        "--path",
        mutation.to_windows_path(index_path),
    ]
    if headless:
        arguments.insert(1, "--headless")
    opened = mutation.run_windows_cli(
        cli_path,
        arguments,
        timeout=max(60, min(timeout, 180)),
    )
    value = opened.get("value")
    session_id = (
        str(value.get("sessionId") or "")
        if isinstance(value, dict)
        else ""
    )
    if not session_id:
        raise RuntimeError("EDA open --headless returned no sessionId")
    return session_id


def close_session_quiet(
    cli_path: str,
    session_id: str,
) -> list[str]:
    errors: list[str] = []
    if not session_id:
        return errors
    try:
        mutation.run_windows_cli(
            cli_path,
            [
                "session",
                "close",
                "--session",
                session_id,
                "--destroy",
            ],
            timeout=60,
        )
    except Exception as error:  # noqa: BLE001
        errors.append(str(error))
    return errors


def context_info(
    index_path: Path,
    layout: mutation.ProjectLayout,
    cli_path: str,
    session_id: str,
) -> dict[str, Any]:
    env = os.environ.copy()
    env["EDA_CLI"] = cli_path
    env["EDA_FIXER_SESSION_ID"] = session_id
    _, payload, _, _ = run_tool_json(
        [
            CONTEXT_BIN,
            "--project",
            index_path,
            "--schematic",
            layout.schematic_name,
            "--page",
            layout.page_name,
        ],
        env=env,
        timeout=180,
    )
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise RuntimeError("context did not return an ok object")
    return payload


def snapshot_create(
    project_root: Path,
    snapshot_root: Path,
) -> dict[str, Any]:
    _, payload, _, _ = run_tool_json(
        [
            SNAPSHOT_BIN,
            "create",
            "--project",
            project_root,
            "--target",
            snapshot_root,
        ],
        timeout=120,
    )
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise RuntimeError("snapshot create failed")
    return payload


def snapshot_compare(
    project_root: Path,
    snapshot_root: Path,
) -> dict[str, Any]:
    _, payload, _, _ = run_tool_json(
        [
            SNAPSHOT_BIN,
            "compare",
            "--project",
            project_root,
            "--root",
            snapshot_root,
        ],
        timeout=120,
    )
    if not isinstance(payload, dict):
        raise RuntimeError("snapshot compare returned no object")
    return payload


def issue_matches_mutation(
    item: dict[str, Any],
    mutation_id: str,
    metadata: dict[str, Any],
) -> bool:
    code = str(item.get("code") or "")
    rule = str(item.get("rule") or "")
    designator = str(item.get("designator") or "")
    primitive_ids = {
        str(value)
        for value in (item.get("primitiveIds") or [])
        if isinstance(value, (str, int))
    }
    evidence = item.get("evidence")
    if not isinstance(evidence, dict):
        evidence = {}

    if mutation_id == "duplicate_designator":
        target_id = str(metadata.get("targetComponentId") or "")
        source_id = str(metadata.get("sourceComponentId") or "")
        source_designator = str(
            metadata.get("sourceDesignator") or ""
        )
        return (
            code == "DUPLICATE_DESIGNATOR"
            or rule == "REPEATREFDES"
        ) and (
            designator == source_designator
            or bool(primitive_ids & {target_id, source_id})
            or str(item.get("currentDesignator") or "")
            == source_designator
        )

    if mutation_id == "unassigned_designator":
        target_id = str(metadata.get("targetComponentId") or "")
        return (
            code == "UNASSIGNED_DESIGNATOR"
            or rule == "AUTOREFDES"
        ) and (not primitive_ids or target_id in primitive_ids)

    if mutation_id == "disconnect_connected_pin":
        if code not in {"PIN_NO_NET_NO_NC", "FLOATING_PIN"}:
            return False
        target_designator = str(
            metadata.get("designator") or ""
        )
        pin_number = str(metadata.get("pinNumber") or "")
        pin_id = str(metadata.get("pinId") or "")
        designator_match = (
            not target_designator
            or designator == target_designator
            or designator == ""
        )
        pin_match = (
            (pin_number and str(evidence.get("pinNumber") or "")
             == pin_number)
            or (pin_id and pin_id in primitive_ids)
        )
        return designator_match and pin_match

    if mutation_id == "inject_dangling_wire":
        wire_id = str(metadata.get("wireId") or "")
        return (
            code == "DANGLING_WIRE" or rule == "SHOWDANDLING"
        ) and (not wire_id or wire_id in primitive_ids)

    if mutation_id == "inject_floating_wire":
        wire_id = str(metadata.get("wireId") or "")
        return (
            code == "SHOWFLOATING" or rule == "SHOWFLOATING"
        ) and (not wire_id or wire_id in primitive_ids)

    return False


def find_target_issue(
    detect_document: dict[str, Any],
    mutation_id: str,
    metadata: dict[str, Any],
) -> dict[str, Any] | None:
    issues = detect_document.get("issues")
    if not isinstance(issues, list):
        return None
    matches = [
        issue
        for issue in issues
        if isinstance(issue, dict)
        and issue_matches_mutation(
            issue, mutation_id, metadata
        )
    ]
    return matches[0] if matches else None


def find_target_action(
    plan_document: dict[str, Any],
    mutation_id: str,
    metadata: dict[str, Any],
) -> dict[str, Any] | None:
    actions = plan_document.get("actions")
    if not isinstance(actions, list):
        return None
    matches = [
        action
        for action in actions
        if isinstance(action, dict)
        and issue_matches_mutation(
            action, mutation_id, metadata
        )
    ]
    if not matches:
        return None
    if mutation_id == "disconnect_connected_pin":
        for action in matches:
            if action.get("code") == "PIN_NO_NET_NO_NC":
                return action
    return matches[0]


def decide_repair_route(
    mutation_id: str,
    action: dict[str, Any],
) -> dict[str, Any]:
    status = str(action.get("status") or "")
    code = str(action.get("code") or "")
    selected = str(action.get("selectedAction") or "")
    allowed = [
        str(item)
        for item in (action.get("allowedActions") or [])
        if isinstance(item, str)
    ]
    if (
        status == "ready_for_auto"
        and selected == "rename_designator"
        and action.get("autoRepairable") is True
    ):
        return {
            "decision": "auto_repair",
            "action": "rename_designator",
            "requiresApproval": False,
            "executable": True,
            "reason": str(action.get("reason") or ""),
        }
    if status == "awaiting_approval":
        if (
            code == "DANGLING_WIRE"
            and "remove_dangling_wire" in allowed
        ):
            return {
                "decision": "approved_evaluation_action",
                "action": "remove_dangling_wire",
                "requiresApproval": True,
                "executable": True,
                "reason": str(action.get("reason") or ""),
            }
        if (
            code in {"PIN_NO_NET_NO_NC", "FLOATING_PIN"}
            and "set_no_connect" in allowed
        ):
            return {
                "decision": "approved_evaluation_action",
                "action": "set_no_connect",
                "requiresApproval": True,
                "executable": True,
                "reason": str(action.get("reason") or ""),
            }
    if status == "suggestion_only":
        return {
            "decision": "policy_refused",
            "action": "",
            "requiresApproval": False,
            "executable": False,
            "reason": str(action.get("reason") or ""),
        }
    if status == "blocked":
        decision = (
            "planner_blocked"
            if code in AUTO_CODES
            else "policy_refused"
        )
        return {
            "decision": decision,
            "action": "",
            "requiresApproval": False,
            "executable": False,
            "reason": str(action.get("reason") or ""),
        }
    return {
        "decision": "needs_manual_review",
        "action": "",
        "requiresApproval": False,
        "executable": False,
        "reason": str(action.get("reason") or ""),
    }


def filtered_plan(
    plan_document: dict[str, Any],
    action: dict[str, Any],
) -> dict[str, Any]:
    return {
        "ok": True,
        "mode": "plan-only",
        "summary": {"actions": 1},
        "actions": [copy.deepcopy(action)],
        "netImpacts": plan_document.get(
            "netImpacts", {}
        ),
    }


def prepare_plan_for_repair(
    *,
    case_dir: Path,
    mutation_id: str,
    mutation_plan: mutation.MutationPlan,
    detect_document: dict[str, Any],
) -> tuple[Path, dict[str, Any], dict[str, Any], dict[str, Any]]:
    detect_path = case_dir / "pre-detect.json"
    write_json(detect_path, detect_document)
    _, plan_document, _, _ = run_tool_json(
        [PLAN_BIN, "--input", detect_path],
        timeout=120,
    )
    if not isinstance(plan_document, dict):
        raise RuntimeError("plan did not return an object")
    write_json(case_dir / "plan-raw.json", plan_document)
    action = find_target_action(
        plan_document,
        mutation_id,
        mutation_plan.metadata,
    )
    if action is None:
        raise RuntimeError(
            f"target issue not found in plan for {mutation_id}"
        )
    route = decide_repair_route(mutation_id, action)
    if not route["executable"]:
        return (
            case_dir / "plan-raw.json",
            plan_document,
            route,
            {},
        )
    filtered = filtered_plan(plan_document, action)
    filtered_path = case_dir / "plan-target.json"
    write_json(filtered_path, filtered)
    return (
        filtered_path,
        plan_document,
        route,
        action,
    )


def approve_plan(
    *,
    plan_path: Path,
    snapshot_root: Path,
    issue_id: str,
    action: str,
    mutation_id: str,
) -> Path:
    approved_path = plan_path.parent / "plan-approved.json"
    env = os.environ.copy()
    _, payload, _, _ = run_tool_json(
        [
            APPROVE_BIN,
            "--input",
            plan_path,
            "--issue-id",
            issue_id,
            "--action",
            action,
            "--output",
            approved_path,
            "--snapshot-root",
            snapshot_root,
            "--selection-source",
            "mutation-evaluation",
            "--note",
            f"Automated repair evaluation for {mutation_id}",
        ],
        env=env,
        timeout=120,
    )
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise RuntimeError("approve did not return an ok object")
    return approved_path


def run_safe_run(
    *,
    plan_path: Path,
    session_id: str,
    project_id: str,
    schematic: str,
    page: str,
    project_root: Path,
    snapshot_root: Path,
    rescue: Path,
    cli_path: str,
    timeout: int,
) -> tuple[int, dict[str, Any] | None, str, str]:
    return run_tool_json(
        [
            SAFE_RUN_BIN,
            "--plan",
            plan_path,
            "--session",
            session_id,
            "--project-id",
            project_id,
            "--schematic",
            schematic,
            "--page",
            page,
            "--project-path",
            project_root,
            "--snapshot-root",
            snapshot_root,
            "--rescue",
            rescue,
            "--apply",
            "--keep-server",
            "--cli",
            cli_path,
        ],
        timeout=timeout,
        allow_nonzero=True,
    )


def evaluate_repair_case(
    *,
    mutation_plan: mutation.MutationPlan,
    source_layout: mutation.ProjectLayout,
    run_root: Path,
    cli_path: str,
    timeout: int,
    headless: bool,
) -> dict[str, Any]:
    case_dir = run_root / "repair" / mutation_plan.mutation_id
    project_dir = case_dir / "project"
    project_name = (
        f"repair_{mutation_plan.mutation_id}_"
        f"{run_root.name[-8:]}"
    )
    result: dict[str, Any] = {
        "id": mutation_plan.mutation_id,
        "description": mutation_plan.description,
        "status": "error",
        "repairDecision": "",
        "repairAction": "",
        "repairAttempted": False,
        "repairSuccess": False,
        "safeRunStatus": "",
        "targetIssueBefore": None,
        "targetIssueAfter": None,
        "rollbackTriggered": False,
        "rollbackVerified": False,
        "failures": [],
        "metadata": mutation_plan.metadata,
    }
    session_id = ""
    try:
        print(
            f"[repair-eval] {mutation_plan.mutation_id}: 准备副本...",
            file=sys.stderr,
            flush=True,
        )
        index_path = mutation.prepare_project_copy(
            source_layout,
            project_dir,
            project_name,
            insertion_lines=mutation_plan.lines,
        )
        session_id = open_headless_session(
            cli_path,
            index_path,
            timeout,
            headless=headless,
        )
        ctx = context_info(
            index_path, source_layout, cli_path, session_id
        )
        print(
            f"[repair-eval] {mutation_plan.mutation_id}: 修复前检测...",
            file=sys.stderr,
            flush=True,
        )
        pre_detect = mutation.run_detect(
            index_path,
            source_layout,
            cli_path,
            timeout,
            session_id=session_id,
        )
        target_before = find_target_issue(
            pre_detect,
            mutation_plan.mutation_id,
            mutation_plan.metadata,
        )
        result["targetIssueBefore"] = (
            {
                "code": target_before.get("code"),
                "fingerprint": target_before.get("fingerprint", ""),
                "primitiveIds": list(
                    target_before.get("primitiveIds") or []
                ),
                "rule": target_before.get("rule", ""),
            }
            if target_before
            else None
        )
        if target_before is None:
            result["status"] = "target_not_detected"
            result["failures"].append(
                "target mutation issue was not present in pre-repair detect"
            )
            return result

        plan_path, plan_document, route, action = (
            prepare_plan_for_repair(
                case_dir=case_dir,
                mutation_id=mutation_plan.mutation_id,
                mutation_plan=mutation_plan,
                detect_document=pre_detect,
            )
        )
        result["repairDecision"] = route["decision"]
        result["repairAction"] = route["action"]
        result["repairReason"] = route["reason"]
        action = action or {}
        result["plannedAction"] = {
            "issueId": action.get("issueId", ""),
            "code": action.get("code", ""),
            "status": action.get("status", ""),
            "selectedAction": action.get("selectedAction", ""),
            "proposedDesignator": action.get(
                "proposedDesignator", ""
            ),
            "targetPrimitiveId": action.get(
                "targetPrimitiveId", ""
            ),
            "allowedActions": list(
                action.get("allowedActions") or []
            ),
        }
        if not route["executable"]:
            result["status"] = route["decision"]
            print(
                f"[repair-eval] {mutation_plan.mutation_id}: "
                f"{route['decision']}",
                file=sys.stderr,
                flush=True,
            )
            return result

        snapshot_root = case_dir / "snapshot"
        rescue = case_dir / "rescue"
        snapshot_create(project_dir, snapshot_root)
        before_manifest = mutation.file_manifest(project_dir)

        if route["requiresApproval"]:
            approved_path = approve_plan(
                plan_path=plan_path,
                snapshot_root=snapshot_root,
                issue_id=str(action.get("issueId") or ""),
                action=route["action"],
                mutation_id=mutation_plan.mutation_id,
            )
        else:
            approved_path = plan_path
        result["repairAttempted"] = True
        print(
            f"[repair-eval] {mutation_plan.mutation_id}: "
            f"safe_run ({route['action']})...",
            file=sys.stderr,
            flush=True,
        )
        rc, safe_payload, _, safe_stderr = run_safe_run(
            plan_path=approved_path,
            session_id=session_id,
            project_id=str(ctx.get("projectId") or ""),
            schematic=str(
                ctx.get("schematicName")
                or source_layout.schematic_name
            ),
            page=str(
                ctx.get("pageName") or source_layout.page_name
            ),
            project_root=project_dir,
            snapshot_root=snapshot_root,
            rescue=rescue,
            cli_path=cli_path,
            timeout=timeout,
        )
        safe_status = (
            str(safe_payload.get("status") or "")
            if isinstance(safe_payload, dict)
            else ""
        )
        result["safeRunStatus"] = safe_status
        result["safeRunReturnCode"] = rc
        print(
            f"[repair-eval] {mutation_plan.mutation_id}: "
            f"safe_run={safe_status or rc}",
            file=sys.stderr,
            flush=True,
        )

        if rc == 0 and safe_status == "applied_and_verified":
            print(
                f"[repair-eval] {mutation_plan.mutation_id}: "
                "修复后检测...",
                file=sys.stderr,
                flush=True,
            )
            post_detect = mutation.run_detect(
                index_path,
                source_layout,
                cli_path,
                timeout,
                session_id=session_id,
            )
            target_after = find_target_issue(
                post_detect,
                mutation_plan.mutation_id,
                mutation_plan.metadata,
            )
            result["targetIssueAfter"] = (
                {
                    "code": target_after.get("code"),
                    "fingerprint": target_after.get(
                        "fingerprint", ""
                    ),
                    "primitiveIds": list(
                        target_after.get("primitiveIds") or []
                    ),
                }
                if target_after
                else None
            )
            if target_after is None:
                result["status"] = "repaired"
                result["repairSuccess"] = True
            else:
                result["status"] = "repair_not_verified"
                result["failures"].append(
                    "safe_run succeeded but target issue persisted in "
                    "post-repair detection"
                )
            return result

        if safe_status == "rolled_back":
            compare = snapshot_compare(project_dir, snapshot_root)
            after_manifest = mutation.file_manifest(project_dir)
            verified = (
                bool(safe_payload.get("recoveryVerified"))
                and compare.get("identical") is True
                and before_manifest == after_manifest
            )
            result["status"] = "rolled_back"
            result["rollbackTriggered"] = True
            result["rollbackVerified"] = verified
            result["rollbackFailure"] = safe_payload.get(
                "failure"
            )
            if not verified:
                result["failures"].append(
                    "safe_run rollback did not restore identical bytes"
                )
            return result

        result["status"] = "repair_failed"
        result["failures"].append(
            (
                "safe_run failed without rollback"
                + (
                    f": {safe_payload}"
                    if isinstance(safe_payload, dict)
                    else ""
                )
            )
        )
        if safe_stderr.strip():
            result["failures"].append(safe_stderr[-1000:])
        return result
    except Exception as error:  # noqa: BLE001
        result["status"] = "error"
        result["failures"].append(str(error))
        return result
    finally:
        if session_id:
            close_session_quiet(cli_path, session_id)


def choose_rollback_fault_action(
    view: mutation.DocumentView,
) -> dict[str, Any] | None:
    components = view.components
    if len(components) < 2:
        return None
    occupied = components[0]
    target = next(
        (
            component
            for component in components[1:]
            if component.designator != occupied.designator
        ),
        None,
    )
    if target is None:
        return None
    target_id = str(target.component.outer.get("id") or "")
    if not target_id:
        return None
    return {
        "issueId": "rollback-fault-1",
        "code": "DUPLICATE_DESIGNATOR",
        "fingerprint": (
            f"mutation-rollback-fault:{target_id}"
        ),
        "designator": occupied.designator,
        "status": "ready_for_auto",
        "riskLevel": "auto",
        "autoRepairable": True,
        "requiresHumanApproval": False,
        "selectedAction": "rename_designator",
        "primitiveIds": [target_id],
        "targetPrimitiveId": target_id,
        "currentDesignator": target.designator,
        "proposedDesignator": occupied.designator,
        "allowedActions": ["rename_designator"],
        "reason": "Injected occupied-designator collision",
    }


def evaluate_rollback_fault(
    *,
    source_layout: mutation.ProjectLayout,
    view: mutation.DocumentView,
    run_root: Path,
    cli_path: str,
    timeout: int,
    headless: bool = True,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": "rollback_existing_designator_collision",
        "description": (
            "Inject an occupied-designator rename collision and verify "
            "safe_run restores the pre-repair snapshot."
        ),
        "status": "error",
        "rollbackTriggered": False,
        "rollbackVerified": False,
        "recoveryVerified": False,
        "bytesIdentical": False,
        "safeRunStatus": "",
        "failures": [],
    }
    fault_action = choose_rollback_fault_action(view)
    if fault_action is None:
        result["status"] = "skipped"
        result["failures"].append(
            "fewer than two ordinary components with distinct designators"
        )
        return result

    case_dir = run_root / "rollback-fault"
    project_dir = case_dir / "project"
    project_name = f"rollback_fault_{run_root.name[-8:]}"
    session_id = ""
    try:
        print(
            "[repair-eval] 准备回滚故障副本...",
            file=sys.stderr,
            flush=True,
        )
        index_path = mutation.prepare_project_copy(
            source_layout,
            project_dir,
            project_name,
        )
        session_id = open_headless_session(
            cli_path,
            index_path,
            timeout,
            headless=headless,
        )
        ctx = context_info(
            index_path, source_layout, cli_path, session_id
        )
        snapshot_root = case_dir / "snapshot"
        rescue = case_dir / "rescue"
        snapshot_create(project_dir, snapshot_root)
        before_manifest = mutation.file_manifest(project_dir)
        plan_path = case_dir / "rollback-fault-plan.json"
        write_json(
            plan_path,
            {
                "ok": True,
                "mode": "plan-only",
                "summary": {"actions": 1},
                "actions": [fault_action],
            },
        )
        print(
            "[repair-eval] 运行回滚故障 safe_run...",
            file=sys.stderr,
            flush=True,
        )
        rc, safe_payload, _, safe_stderr = run_safe_run(
            plan_path=plan_path,
            session_id=session_id,
            project_id=str(ctx.get("projectId") or ""),
            schematic=str(
                ctx.get("schematicName")
                or source_layout.schematic_name
            ),
            page=str(
                ctx.get("pageName") or source_layout.page_name
            ),
            project_root=project_dir,
            snapshot_root=snapshot_root,
            rescue=rescue,
            cli_path=cli_path,
            timeout=timeout,
        )
        safe_status = (
            str(safe_payload.get("status") or "")
            if isinstance(safe_payload, dict)
            else ""
        )
        result["safeRunStatus"] = safe_status
        result["safeRunReturnCode"] = rc
        print(
            f"[repair-eval] 回滚故障 safe_run="
            f"{safe_status or rc}",
            file=sys.stderr,
            flush=True,
        )
        if safe_status == "rolled_back":
            compare = snapshot_compare(project_dir, snapshot_root)
            after_manifest = mutation.file_manifest(project_dir)
            result["rollbackTriggered"] = True
            result["recoveryVerified"] = bool(
                safe_payload.get("recoveryVerified")
            )
            result["bytesIdentical"] = (
                compare.get("identical") is True
                and before_manifest == after_manifest
            )
            result["rollbackVerified"] = (
                result["recoveryVerified"]
                and result["bytesIdentical"]
            )
            result["status"] = (
                "verified"
                if result["rollbackVerified"]
                else "rollback_mismatch"
            )
            return result
        result["status"] = (
            "rollback_not_triggered"
            if rc == 0
            else "failed"
        )
        result["failures"].append(
            "safe_run did not report rolled_back"
        )
        if safe_stderr.strip():
            result["failures"].append(safe_stderr[-1000:])
        return result
    except Exception as error:  # noqa: BLE001
        result["status"] = "error"
        result["failures"].append(str(error))
        return result
    finally:
        if session_id:
            close_session_quiet(cli_path, session_id)


def rate(part: int, total: int) -> float | None:
    return round(part / total, 4) if total else None


def build_report(
    *,
    mode: str,
    layout: mutation.ProjectLayout,
    baseline_detect: dict[str, Any] | None,
    mutation_results: list[dict[str, Any]],
    rollback_checks: list[dict[str, Any]],
    source_unchanged: bool,
    cleanup_errors: list[str],
    work_root: Path,
    kept_workspace: str,
) -> dict[str, Any]:
    if mode == "dry-run":
        summary = {
            "mutationCount": len(mutation_results),
            "repairAttempts": 0,
            "repaired": 0,
            "repairSuccessRate": None,
            "plannerBlocked": 0,
            "policyRefused": 0,
            "rollbackAttempts": 0,
            "rollbackSuccesses": 0,
            "rollbackRate": None,
            "sourceUnchanged": source_unchanged,
        }
    else:
        attempts = sum(
            1
            for item in mutation_results
            if item.get("repairAttempted") is True
        )
        repaired = sum(
            1
            for item in mutation_results
            if item.get("repairSuccess") is True
        )
        planner_blocked = sum(
            1
            for item in mutation_results
            if item.get("status") == "planner_blocked"
        )
        policy_refused = sum(
            1
            for item in mutation_results
            if item.get("status") == "policy_refused"
        )
        rollback_attempts = len(rollback_checks)
        rollback_successes = sum(
            1
            for item in rollback_checks
            if item.get("rollbackVerified") is True
        )
        summary = {
            "mutationCount": len(mutation_results),
            "repairAttempts": attempts,
            "repaired": repaired,
            "repairFailures": attempts - repaired,
            "repairSuccessRate": rate(repaired, attempts),
            "plannerBlocked": planner_blocked,
            "policyRefused": policy_refused,
            "rollbackAttempts": rollback_attempts,
            "rollbackSuccesses": rollback_successes,
            "rollbackRate": rate(
                rollback_successes, rollback_attempts
            ),
            "sourceUnchanged": source_unchanged,
        }
    baseline = (
        baseline_detect
        if isinstance(baseline_detect, dict)
        else {}
    )
    return {
        "schemaVersion": SCHEMA_VERSION,
        "mode": mode,
        "generatedAtUnix": int(time.time()),
        "project": {
            "projectKind": layout.kind,
            "sourcePath": str(layout.index_path),
            "sourceRoot": str(layout.source_root),
            "indexFile": layout.index_path.name,
            "schematicName": layout.schematic_name,
            "pageName": layout.page_name,
            "sheetUuid": layout.sheet_uuid,
            "sourceFile": layout.source_relpath.as_posix(),
            "workRoot": str(work_root),
            "baselineIssueCount": len(
                mutation.issue_map(baseline)
            ),
            "baselineCodeCounts": mutation.issue_code_counts(
                baseline
            ),
        },
        "summary": summary,
        "mutationResults": mutation_results,
        "rollbackChecks": rollback_checks,
        "cleanup": {
            "sessionErrors": cleanup_errors,
            "keptWorkspace": kept_workspace,
        },
        "limitations": [
            "Only policy-allowed repair actions are executed; planner "
            "blocked and policy-refused mutations are reported as guards, "
            "not repair attempts.",
            "Repair success is verified by safe_run applied_and_verified "
            "plus an independent post-repair detection pass.",
            "Rollback success requires safe_run rolled_back, "
            "recoveryVerified, snapshot compare identical, and identical "
            "project bytes before and after.",
            "The source project is read-only and is hash-checked before "
            "and after the evaluation.",
        ],
    }


def markdown_escape(value: Any) -> str:
    return str(value if value is not None else "").replace(
        "|", "\\|"
    ).replace("\n", " ")


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    project = report["project"]
    generated = time.strftime(
        "%Y-%m-%d %H:%M:%S",
        time.localtime(report["generatedAtUnix"]),
    )
    repair_rate = (
        "未评估"
        if summary["repairSuccessRate"] is None
        else f"{summary['repairSuccessRate'] * 100:.1f}%"
    )
    rollback_rate = (
        "未评估"
        if summary["rollbackRate"] is None
        else f"{summary['rollbackRate'] * 100:.1f}%"
    )
    lines = [
        "# EDA AI Fixer 真实工程修复与回滚评测报告",
        "",
        f"- 模式：`{report['mode']}`",
        f"- 生成时间：{generated}",
        f"- 工程格式：`{project['projectKind']}`",
        f"- 原理图：`{project['schematicName']}` / "
        f"`{project['pageName']}`",
        f"- 源工程保持不变：`{summary['sourceUnchanged']}`",
        f"- 变异用例：{summary['mutationCount']}",
        f"- 修复尝试：{summary['repairAttempts']}，"
        f"成功：{summary.get('repaired', 0)}，"
        f"修复成功率：{repair_rate}",
        f"- 规划拦截：{summary.get('plannerBlocked', 0)}，"
        f"策略拒绝：{summary.get('policyRefused', 0)}",
        f"- 回滚检查：{summary['rollbackAttempts']}，"
        f"成功：{summary['rollbackSuccesses']}，"
        f"回滚成功率：{rollback_rate}",
        "",
        "## 变异修复结果",
        "",
        "| 变异 | 修复决策 | 修复动作 | 状态 | 修复成功 | 回滚验证 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in report["mutationResults"]:
        lines.append(
            "| "
            + " | ".join(
                [
                    markdown_escape(item.get("id")),
                    markdown_escape(
                        item.get("repairDecision")
                    ),
                    markdown_escape(item.get("repairAction")),
                    markdown_escape(item.get("status")),
                    markdown_escape(item.get("repairSuccess")),
                    markdown_escape(
                        item.get("rollbackVerified")
                    ),
                ]
            )
            + " |"
        )

    lines.extend(["", "## 回滚检查", ""])
    if not report["rollbackChecks"]:
        lines.append("无可执行回滚检查。")
    for item in report["rollbackChecks"]:
        detail = ""
        if item.get("failureStage"):
            detail = (
                f"；stage={item.get('failureStage')}"
                f"；reason={item.get('failureReason')}"
            )
        lines.append(
            f"- `{item.get('id')}`：{item.get('status')}；"
            f"recoveryVerified={item.get('recoveryVerified')}；"
            f"bytesIdentical={item.get('bytesIdentical')}{detail}"
        )

    errors = [
        item
        for item in report["mutationResults"]
        if item.get("failures")
    ]
    if errors:
        lines.extend(["", "## 失败详情", ""])
        for item in errors:
            lines.append(
                f"- `{item.get('id')}`："
                + "; ".join(item.get("failures") or [])
            )

    lines.extend(
        [
            "",
            "## 清理与限制",
            "",
            f"- 会话清理错误：{len(report['cleanup']['sessionErrors'])}",
            f"- 保留临时目录："
            f"`{report['cleanup']['keptWorkspace'] or '无'}`",
        ]
    )
    for limitation in report["limitations"]:
        lines.append(f"- {limitation}")
    lines.append("")
    return "\n".join(lines)


def parse_arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate repair and rollback outcomes on temporary copies "
            "of .eprj3/.epro2 projects"
        )
    )
    parser.add_argument(
        "project_path",
        nargs="?",
        default="",
    )
    parser.add_argument(
        "--project",
        dest="project_option",
        default="",
    )
    parser.add_argument("--schematic", default="")
    parser.add_argument("--page", default="")
    parser.add_argument("--cli", default="")
    parser.add_argument("--baseline-detect", default="")
    parser.add_argument("--mutations", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-rollback", action="store_true")
    parser.add_argument(
        "--output-dir",
        default=str(
            ROOT / "build" / "project-repair-report"
        ),
    )
    parser.add_argument("--work-root", default="")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--keep-workspace", action="store_true")
    parser.add_argument("--visible-sessions", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_arguments(
        sys.argv[1:] if argv is None else argv
    )
    if args.project_path and args.project_option:
        raise ValueError(
            "pass project positionally or via --project, not both"
        )
    project_path = mutation.discover_project_path(
        args.project_option or args.project_path
    )
    layout = mutation.resolve_project_layout(
        str(project_path), args.schematic, args.page
    )
    selected = mutation.selected_mutations(
        args.mutations
    )
    source_before = mutation.source_snapshot(layout)

    baseline_detect: dict[str, Any] | None = None
    if args.baseline_detect:
        baseline_detect = load_json(
            Path(args.baseline_detect).expanduser().resolve()
        )
        if not isinstance(baseline_detect, dict):
            raise ValueError(
                "baseline detect must be a JSON object"
            )

    work_root = (
        Path(args.work_root).expanduser().resolve()
        if args.work_root
        else mutation.default_work_root()
    )
    work_root.mkdir(parents=True, exist_ok=True)
    mutation.ensure_safe_work_root(work_root, layout)
    run_root = Path(
        tempfile.mkdtemp(
            prefix="eda-fixer-repair-",
            dir=str(work_root),
        )
    )
    run_token = hashlib.sha256(
        str(run_root).encode("utf-8")
    ).hexdigest()[:8]

    cleanup_errors: list[str] = []
    mutation_results: list[dict[str, Any]] = []
    rollback_checks: list[dict[str, Any]] = []
    keep_workspace = bool(args.keep_workspace)
    mode = "dry-run" if args.dry_run else "real-project-repair"
    execution_layout: mutation.ProjectLayout | None = None
    try:
        if layout.kind == "epro2":
            print(
                "[repair-eval] 转换 .epro2 为临时 .eprj3...",
                file=sys.stderr,
                flush=True,
            )
        execution_layout = (
            mutation.convert_epro2_to_eprj3(
                layout,
                run_root / "converted-source",
                f"repair_source_{run_token}",
            )
            if layout.kind == "epro2"
            else layout
        )
        view_path, view_text = mutation.layout_source_text(
            execution_layout
        )
        view = mutation.analyze_document(
            view_path,
            execution_layout.sheet_uuid,
            text=view_text,
        )

        if not args.dry_run:
            cli_path = mutation.discover_eda_cli(args.cli)
            if baseline_detect is None:
                print(
                    "[repair-eval] 运行基线检测...",
                    file=sys.stderr,
                    flush=True,
                )
                baseline_root = run_root / "baseline"
                baseline_name = f"repair_baseline_{run_token}"
                baseline_index = mutation.prepare_project_copy(
                    execution_layout,
                    baseline_root / "project",
                    baseline_name,
                )
                baseline_detect, cleanup = (
                    mutation.run_managed_detection(
                        baseline_index,
                        execution_layout,
                        cli_path,
                        args.timeout,
                        headless=not args.visible_sessions,
                    )
                )
                if not cleanup.get("closed"):
                    cleanup_errors.append(
                        str(cleanup.get("error") or "")
                    )
            plans = mutation.build_all_mutation_plans(
                view, baseline_detect, selected
            )
            for plan in plans:
                if not plan.planned:
                    print(
                        f"[repair-eval] {plan.mutation_id}: "
                        "skipped",
                        file=sys.stderr,
                        flush=True,
                    )
                    mutation_results.append(
                        {
                            "id": plan.mutation_id,
                            "description": plan.description,
                            "status": "skipped",
                            "repairDecision": "mutation_not_applicable",
                            "repairAction": "",
                            "repairAttempted": False,
                            "repairSuccess": False,
                            "rollbackTriggered": False,
                            "rollbackVerified": False,
                            "failures": [],
                            "skipReason": plan.skipped_reason,
                        }
                    )
                    continue
                print(
                    f"[repair-eval] 开始评测 {plan.mutation_id}...",
                    file=sys.stderr,
                    flush=True,
                )
                result = evaluate_repair_case(
                    mutation_plan=plan,
                    source_layout=execution_layout,
                    run_root=run_root,
                    cli_path=cli_path,
                    timeout=args.timeout,
                    headless=not args.visible_sessions,
                )
                mutation_results.append(result)
                if result.get("rollbackTriggered"):
                    rollback_failure = (
                        result.get("rollbackFailure")
                        if isinstance(
                            result.get("rollbackFailure"), dict
                        )
                        else {}
                    )
                    failure_reason = str(
                        rollback_failure.get("reason") or ""
                    )
                    failure_result = rollback_failure.get(
                        "result"
                    )
                    if not failure_reason and isinstance(
                        failure_result, dict
                    ):
                        netlist = failure_result.get(
                            "netlistVerification"
                        )
                        if isinstance(netlist, dict) and netlist.get(
                            "unexpectedDifferences"
                        ):
                            failure_reason = (
                                "unexpected netlist change"
                            )
                        else:
                            errors = [
                                str(update.get("error"))
                                for update in (
                                    failure_result.get("updates")
                                    or []
                                )
                                if isinstance(update, dict)
                                and update.get("error")
                            ]
                            failure_reason = "; ".join(errors)
                    rollback_checks.append(
                        {
                            "id": (
                                f"repair_{plan.mutation_id}"
                            ),
                            "status": result.get("status"),
                            "recoveryVerified": result.get(
                                "rollbackVerified"
                            ),
                            "bytesIdentical": result.get(
                                "rollbackVerified"
                            ),
                            "rollbackVerified": result.get(
                                "rollbackVerified"
                            ),
                            "failureStage": rollback_failure.get(
                                "stage", ""
                            ),
                            "failureReason": failure_reason,
                        }
                    )
            if not args.skip_rollback:
                print(
                    "[repair-eval] 运行失败回滚检查...",
                    file=sys.stderr,
                    flush=True,
                )
                rollback_checks.append(
                    evaluate_rollback_fault(
                        source_layout=execution_layout,
                        view=view,
                        run_root=run_root,
                        cli_path=cli_path,
                        timeout=args.timeout,
                        headless=not args.visible_sessions,
                    )
                )
        else:
            plans = mutation.build_all_mutation_plans(
                view, baseline_detect, selected
            )
            for plan in plans:
                mutation_results.append(
                    {
                        "id": plan.mutation_id,
                        "description": plan.description,
                        "status": (
                            "planned"
                            if plan.planned
                            else "skipped"
                        ),
                        "repairDecision": "requires-real-detection",
                        "repairAction": "",
                        "repairAttempted": False,
                        "repairSuccess": False,
                        "rollbackTriggered": False,
                        "rollbackVerified": False,
                        "failures": [],
                        "skipReason": plan.skipped_reason,
                        "metadata": plan.metadata,
                    }
                )
    finally:
        source_after = mutation.source_snapshot(layout)
        source_unchanged = source_after == source_before
        if cleanup_errors:
            keep_workspace = True
        if not keep_workspace:
            try:
                shutil.rmtree(run_root)
            except OSError:
                pass
        kept_workspace = (
            str(run_root)
            if keep_workspace and run_root.exists()
            else ""
        )

    report = build_report(
        mode=mode,
        layout=layout,
        baseline_detect=baseline_detect,
        mutation_results=mutation_results,
        rollback_checks=rollback_checks,
        source_unchanged=source_unchanged,
        cleanup_errors=cleanup_errors,
        work_root=work_root,
        kept_workspace=kept_workspace,
    )
    output_dir = Path(
        args.output_dir
    ).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(
        output_dir / "repair-report.json", report
    )
    (output_dir / "repair-report.md").write_text(
        render_markdown(report),
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))

    if not source_unchanged:
        return 1
    if mode == "dry-run":
        return 0
    has_error = any(
        item.get("status") == "error"
        for item in mutation_results
    ) or any(
        item.get("status") == "error"
        for item in rollback_checks
    )
    return 1 if has_error or cleanup_errors else 0


def cli_entry() -> int:
    try:
        return main()
    except (
        FileNotFoundError,
        ValueError,
        RuntimeError,
        OSError,
        subprocess.SubprocessError,
    ) as error:
        print(f"[repair-eval] 错误: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(cli_entry())
