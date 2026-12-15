#!/usr/bin/env python3
"""Build a compact, read-only context for post-run failure reflection."""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "agent-reflection-context-v1"


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        value = load_json(path)
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def round_artifacts(run_dir: Path, suffix: str) -> list[Path]:
    candidates: list[tuple[int, Path]] = []
    for path in run_dir.glob(f"round-*-{suffix}.json"):
        middle = path.name.removeprefix("round-").split(
            "-", 1
        )[0]
        if middle.isdigit():
            candidates.append((int(middle), path))
    candidates.sort(key=lambda item: item[0])
    return [path for _, path in candidates]


def summarize_detection(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    document = load_object(path)
    issues = document.get("issues")
    if not isinstance(issues, list):
        issues = []
    counts = Counter(
        str(issue.get("code") or "UNKNOWN")
        for issue in issues
        if isinstance(issue, dict)
    )
    return {
        "artifact": path.name,
        "issueCount": len(issues),
        "summary": document.get("summary", {}),
        "codeCounts": dict(
            sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        ),
    }


def summarize_apply_result(result: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {}
    updates = result.get("updates")
    compact_updates = []
    if isinstance(updates, list):
        for update in updates:
            if not isinstance(update, dict):
                continue
            compact_updates.append(
                {
                    "issueId": update.get("issueId", ""),
                    "ok": bool(update.get("ok", False)),
                    "error": update.get("error"),
                    "pinId": update.get("pinId"),
                    "targetId": update.get("targetId"),
                    "targetNet": update.get("targetNet"),
                }
            )
    persisted = result.get("persisted")
    if isinstance(persisted, dict):
        persisted = {
            "ok": bool(persisted.get("ok", False)),
            "error": persisted.get("error"),
            "value": persisted.get("value"),
        }
    drc = result.get("drcRegression")
    if isinstance(drc, dict):
        drc = {
            "targetResolved": drc.get("targetResolved"),
            "introducedCount": len(
                drc.get("introduced")
                if isinstance(drc.get("introduced"), list)
                else []
            ),
            "resolvedCount": len(
                drc.get("resolved")
                if isinstance(drc.get("resolved"), list)
                else []
            ),
            "persistingCount": len(
                drc.get("persisting")
                if isinstance(drc.get("persisting"), list)
                else []
            ),
        }
    netlist = result.get("netlistVerification")
    if isinstance(netlist, dict):
        netlist = {
            "ok": bool(netlist.get("ok", False)),
            "changed": bool(netlist.get("changed", False)),
            "unexpectedDifferences": netlist.get(
                "unexpectedDifferences", []
            ),
            "missingExpectedChanges": netlist.get(
                "missingExpectedChanges", []
            ),
        }
    return {
        "saved": result.get("saved"),
        "persisted": persisted,
        "projectArchiveWrite": result.get("projectArchiveWrite"),
        "updates": compact_updates,
        "pinStates": result.get("pinStates", {}),
        "propertyStates": result.get("propertyStates", {}),
        "netlistVerification": netlist,
        "drcRegression": drc,
    }


def summarize_selected_actions(run_dir: Path, state: dict[str, Any]):
    artifact = str(
        state.get("approvedPlanArtifact")
        or state.get("planArtifact")
        or ""
    )
    path = run_dir / artifact if artifact else None
    if path is None or not path.is_file():
        paths = round_artifacts(run_dir, "approved")
        path = paths[-1] if paths else None
    if path is None or not path.is_file():
        return []
    document = load_object(path)
    actions = document.get("actions")
    if not isinstance(actions, list):
        return []
    result = []
    for action in actions:
        if not isinstance(action, dict):
            continue
        selected_action = str(action.get("selectedAction") or "")
        if not selected_action:
            continue
        result.append(
            {
                "issueId": action.get("issueId", ""),
                "code": action.get("code", ""),
                "selectedAction": selected_action,
                "primitiveIds": list(
                    action.get("primitiveIds") or []
                )[:8],
                "targetNet": action.get("targetNet", ""),
                "property": action.get("property", ""),
                "propertyValue": action.get("propertyValue", ""),
                "selectionSource": (action.get("approval") or {}).get(
                    "selectionSource", ""
                ),
            }
        )
    return result


def build_reflection_context(run_dir: Path) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    state = load_object(run_dir / "run-state.json")
    if not state:
        raise ValueError(f"run-state.json not found under {run_dir}")

    rollback = load_object(run_dir / "rollback.json")
    execution_paths = round_artifacts(run_dir, "execution")
    latest_execution = load_object(
        execution_paths[-1]
    ) if execution_paths else {}

    failure = rollback.get("failure")
    if not isinstance(failure, dict):
        failure = {}
    execution_result = failure.get("result")
    if not isinstance(execution_result, dict):
        execution_result = latest_execution.get("applyResult")
    if not isinstance(execution_result, dict):
        execution_result = latest_execution

    failure_stage = str(
        failure.get("stage")
        or (
            "none"
            if state.get("lastExecutionStatus") == "applied_and_verified"
            else state.get("lastExecutionStatus", "")
        )
        or ""
    )
    compare = rollback.get("compare")
    if not isinstance(compare, dict):
        compare = latest_execution.get("difference")
    if not isinstance(compare, dict):
        compare = {}

    detection_paths = round_artifacts(run_dir, "detect")
    before_detect = (
        summarize_detection(detection_paths[0])
        if detection_paths
        else {}
    )
    after_detect = (
        summarize_detection(detection_paths[-1])
        if detection_paths
        else {}
    )

    rollback_status = str(rollback.get("status") or "")
    recovery_verified = bool(
        rollback.get("recoveryVerified", False)
        or state.get("recoveryVerified", False)
    )
    last_status = str(state.get("lastExecutionStatus") or "")
    if (
        last_status == "applied_and_verified"
        and rollback_status != "rolled_back"
        and not state.get("rolledBack", False)
    ):
        outcome = "success"
    elif rollback_status == "rolled_back" or state.get(
        "rolledBack", False
    ):
        outcome = "rolled_back"
    elif last_status and last_status not in {
        "applied_and_verified",
        "rolled_back",
    }:
        outcome = "failed"
    else:
        outcome = "unknown"
    failure_active = outcome in {"rolled_back", "failed"}
    snapshot_identical = compare.get("identical")
    expected_difference = (
        outcome == "success" and snapshot_identical is False
    )
    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAtUnix": int(time.time()),
        "mode": "read-only",
        "executionAllowed": False,
        "outcome": outcome,
        "constraints": {
            "automaticRetryAllowed": False,
            "requiresHumanApproval": True,
            "doNotInventTargets": True,
        },
        "run": {
            "runId": state.get("runId", run_dir.name),
            "projectPath": state.get("projectPath", ""),
            "schematicName": state.get("schematicName", ""),
            "pageName": state.get("pageName", ""),
            "status": state.get("status", ""),
            "lastExecutionStatus": state.get(
                "lastExecutionStatus", ""
            ),
            "rolledBack": bool(state.get("rolledBack", False)),
            "rollbackStatus": rollback_status,
            "recoveryVerified": recovery_verified,
        },
        "failure": {
            "active": failure_active,
            "stage": failure_stage,
            "rolledBack": rollback_status == "rolled_back",
            "snapshotIdentical": snapshot_identical,
            "snapshotDifferenceExpected": expected_difference,
            "compare": {
                "added": compare.get("added", []),
                "modified": compare.get("modified", []),
                "removed": compare.get("removed", []),
            },
        },
        "comparison": {
            "identical": snapshot_identical,
            "expectedDifference": expected_difference,
            "added": compare.get("added", []),
            "modified": compare.get("modified", []),
            "removed": compare.get("removed", []),
        },
        "transaction": summarize_apply_result(execution_result),
        "selectedActions": summarize_selected_actions(
            run_dir, state
        ),
        "detection": {
            "before": before_detect,
            "after": after_detect,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a compact failure reflection context"
    )
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    context = build_reflection_context(Path(args.run_dir))
    output = json.dumps(context, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(
            output + "\n", encoding="utf-8"
        )
    else:
        print(output)


if __name__ == "__main__":
    main()
