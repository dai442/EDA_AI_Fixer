#!/usr/bin/env python3
"""Assemble a read-only agent plan from detection and AI decisions."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "agent-plan-v1"
EXECUTABLE_ACTIONS = {
    "set_property",
    "connect_pin",
    "set_no_connect",
    "remove_dangling_wire",
    "rename_designator",
}


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def find_detect_artifact(run_dir: Path) -> Path:
    candidates: list[tuple[int, Path]] = []
    for path in run_dir.glob("round-*-detect.json"):
        middle = path.name.removeprefix("round-").split("-", 1)[0]
        if middle.isdigit():
            candidates.append((int(middle), path))
    if not candidates:
        raise FileNotFoundError(
            f"no round-*-detect.json found in {run_dir}"
        )
    return max(candidates, key=lambda item: item[0])[1]


def issue_evidence(issue: dict[str, Any]) -> dict[str, Any]:
    evidence = issue.get("evidence")
    return evidence if isinstance(evidence, dict) else {}


def first_nonempty(*values: Any) -> Any:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
        if value not in (None, "", [], {}):
            return value
    return None


def issue_designator(issue: dict[str, Any]) -> str:
    return str(
        first_nonempty(
            issue.get("designator"),
            issue_evidence(issue).get("designator"),
            issue_evidence(issue).get("reference"),
        )
        or ""
    )


def issue_net(issue: dict[str, Any]) -> str:
    evidence = issue_evidence(issue)
    return str(
        first_nonempty(
            issue.get("net"),
            evidence.get("net"),
            evidence.get("currentNet"),
            evidence.get("powerNet"),
        )
        or ""
    )


def issue_fingerprint(issue: dict[str, Any]) -> str:
    return str(issue.get("fingerprint") or "")


def action_candidates(decision: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = decision.get("candidates")
    if not isinstance(candidates, list):
        return []
    return [
        candidate
        for candidate in candidates
        if isinstance(candidate, dict)
    ]


def choose_candidate(
    record: dict[str, Any],
) -> dict[str, Any] | None:
    decision = record.get("decision")
    if isinstance(decision, dict):
        candidates = action_candidates(decision)
        recommended_id = str(
            decision.get("recommendedCandidateId") or ""
        )
        for candidate in candidates:
            if str(candidate.get("candidateId") or "") == recommended_id:
                return candidate
        if candidates:
            return candidates[0]
    selected = record.get("selectedCandidate")
    if isinstance(selected, dict):
        return selected
    return None


def normalize_decision(
    record: dict[str, Any],
    fallback_path: Path,
) -> dict[str, Any]:
    issue = record.get("issue")
    if not isinstance(issue, dict):
        issue = {}
    decision = record.get("decision")
    if not isinstance(decision, dict):
        decision = {}
    candidate = choose_candidate(record) or {}
    candidate_id = str(candidate.get("candidateId") or "")
    action = str(candidate.get("action") or "")
    return {
        "recordId": str(
            record.get("recordId") or fallback_path.stem
        ),
        "createdAtUnix": record.get("createdAtUnix"),
        "status": str(record.get("status") or ""),
        "code": str(issue.get("code") or decision.get("issueCode") or ""),
        "designator": str(issue.get("designator") or ""),
        "fingerprint": str(issue.get("fingerprint") or ""),
        "pcbName": str(issue.get("pcbName") or ""),
        "model": str(record.get("model") or ""),
        "candidateId": candidate_id,
        "action": action,
        "riskLevel": str(candidate.get("riskLevel") or ""),
        "confidence": str(candidate.get("confidence") or ""),
        "reason": str(candidate.get("reason") or ""),
        "impact": str(candidate.get("impact") or ""),
        "recommendedCandidateId": str(
            decision.get("recommendedCandidateId") or ""
        ),
        "riskRanking": list(decision.get("riskRanking") or []),
        "evidenceUsed": list(decision.get("evidenceUsed") or []),
        "contextGaps": list(decision.get("contextGaps") or []),
        "selectedCandidateId": str(
            record.get("selectedCandidateId") or ""
        ),
        "parameters": (
            record.get("parameters")
            if isinstance(record.get("parameters"), dict)
            else {}
        ),
        "executionPerformed": bool(
            record.get("executionPerformed", False)
        ),
    }


def load_decisions(
    decision_dir: Path | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    by_fingerprint: dict[
        str, tuple[tuple[float, float, str], dict[str, Any]]
    ] = {}
    by_issue_id: dict[
        str, tuple[tuple[float, float, str], dict[str, Any]]
    ] = {}
    if decision_dir is None or not decision_dir.is_dir():
        return {}, {}

    paths: list[tuple[float, Path]] = []
    for path in decision_dir.glob("*.json"):
        try:
            paths.append((path.stat().st_mtime, path))
        except OSError:
            continue
    paths.sort(key=lambda item: item[0])

    for mtime, path in paths:
        try:
            record = load_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        normalized = normalize_decision(record, path)
        fingerprint = normalized["fingerprint"]
        record_issue = record.get("issue")
        issue_id = (
            str(record_issue.get("issueId") or "")
            if isinstance(record_issue, dict)
            else ""
        )
        created = normalized.get("createdAtUnix")
        created_key = (
            float(created)
            if isinstance(created, (int, float))
            else 0.0
        )
        order = (created_key, mtime, path.name)
        for mapping, key in (
            (by_fingerprint, fingerprint),
            (by_issue_id, issue_id),
        ):
            if key and (
                key not in mapping or order >= mapping[key][0]
            ):
                mapping[key] = (order, normalized)
    return (
        {key: value[1] for key, value in by_fingerprint.items()},
        {key: value[1] for key, value in by_issue_id.items()},
    )


def group_descriptor(issue: dict[str, Any]) -> tuple[str, str]:
    coordination = str(issue.get("coordinationGroupId") or "")
    if coordination:
        return f"coordination:{coordination}", "coordination"
    designator = issue_designator(issue)
    if designator:
        return f"component:{designator}", "component"
    net = issue_net(issue)
    if net:
        return f"net:{net}", "net"
    board_scope = str(
        issue.get("pcbScope") or issue.get("pcbName") or ""
    )
    code = str(issue.get("code") or "")
    if board_scope and code:
        return f"board:{board_scope}:{code}", "board-issue-type"
    return f"issue:{issue.get('issueId', '')}", "issue"


def policy_allowed_actions(issue: dict[str, Any]) -> list[str]:
    policy = issue.get("policy")
    if not isinstance(policy, dict):
        return []
    allowed = policy.get("allowedActions")
    if not isinstance(allowed, list):
        return []
    return [value for value in allowed if isinstance(value, str)]


def recommendation_requires_parameters(
    action: str,
    parameters: dict[str, Any],
) -> bool:
    if action == "connect_pin":
        return not str(parameters.get("targetNet") or "").strip()
    if action == "set_property":
        return not str(parameters.get("value") or "").strip()
    return False


def issue_entry(
    issue: dict[str, Any],
    decision: dict[str, Any] | None,
) -> dict[str, Any]:
    allowed = policy_allowed_actions(issue)
    entry: dict[str, Any] = {
        "issueId": issue.get("issueId", ""),
        "code": issue.get("code", ""),
        "rule": issue.get("rule", ""),
        "source": issue.get("source", ""),
        "severity": issue.get("severity", ""),
        "designator": issue_designator(issue),
        "net": issue_net(issue),
        "fingerprint": issue_fingerprint(issue),
        "baseFingerprint": issue.get("baseFingerprint", ""),
        "pcbIndex": issue.get("pcbIndex"),
        "pcbName": issue.get("pcbName", ""),
        "pcbUuid": issue.get("pcbUuid", ""),
        "pcbScope": issue.get("pcbScope", ""),
        "allowedActions": allowed,
        "primitiveIds": list(issue.get("primitiveIds") or [])[:12],
    }
    if decision is None:
        entry["aiDecision"] = None
        entry["missingAiDecision"] = True
        return entry

    action = decision["action"]
    parameters = decision.get("parameters") or {}
    executable = (
        action in EXECUTABLE_ACTIONS
        and action in allowed
    )
    entry["missingAiDecision"] = False
    entry["aiDecision"] = {
        "recordId": decision["recordId"],
        "createdAtUnix": decision["createdAtUnix"],
        "status": decision["status"],
        "model": decision["model"],
        "candidateId": decision["candidateId"],
        "action": action,
        "riskLevel": decision["riskLevel"],
        "confidence": decision["confidence"],
        "reason": decision["reason"],
        "impact": decision["impact"],
        "evidenceUsed": decision["evidenceUsed"],
        "contextGaps": decision["contextGaps"],
        "executable": executable,
        "requiresHumanApproval": True,
        "requiresParameters": (
            executable
            and recommendation_requires_parameters(
                action, parameters
            )
        ),
        "parameters": parameters,
    }
    return entry


def find_conflicts(
    groups: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    targets: dict[str, list[tuple[str, str]]] = {}
    for group in groups:
        for issue in group["issues"]:
            decision = issue.get("aiDecision")
            if not decision or not decision.get("executable"):
                continue
            for primitive_id in issue.get("primitiveIds") or []:
                targets.setdefault(primitive_id, []).append(
                    (issue["issueId"], decision["action"])
                )

    conflicts: list[dict[str, Any]] = []
    for primitive_id, uses in sorted(targets.items()):
        if len(uses) <= 1:
            continue
        conflicts.append(
            {
                "type": "duplicate_primitive_target",
                "primitiveId": primitive_id,
                "uses": [
                    {"issueId": issue_id, "action": action}
                    for issue_id, action in uses
                ],
                "message": (
                    "Multiple executable recommendations target "
                    "the same primitive"
                ),
            }
        )
    return conflicts


def build_agent_plan(
    detect: dict[str, Any],
    decision_dir: Path | None,
    max_issues: int,
    filter_fingerprints: set[str] | None = None,
    filter_issue_ids: set[str] | None = None,
) -> dict[str, Any]:
    issues = detect.get("issues")
    if not isinstance(issues, list):
        issues = []
    if filter_fingerprints or filter_issue_ids:
        issues = [
            issue
            for issue in issues
            if isinstance(issue, dict)
            and (
                (
                    filter_fingerprints
                    and issue_fingerprint(issue)
                    in filter_fingerprints
                )
                or (
                    filter_issue_ids
                    and str(issue.get("issueId") or "")
                    in filter_issue_ids
                )
            )
        ]
    if max_issues > 0:
        issues = issues[:max_issues]

    by_fingerprint, by_issue_id = load_decisions(decision_dir)
    grouped: dict[str, dict[str, Any]] = {}
    with_decision = 0
    missing_decision = 0
    executable_count = 0
    parameter_needed = 0

    for issue in issues:
        if not isinstance(issue, dict):
            continue
        fingerprint = issue_fingerprint(issue)
        issue_id = str(issue.get("issueId") or "")
        decision = by_fingerprint.get(
            fingerprint, by_issue_id.get(issue_id)
        )
        entry = issue_entry(issue, decision)
        if entry["missingAiDecision"]:
            missing_decision += 1
        else:
            with_decision += 1
            ai_decision = entry["aiDecision"]
            if ai_decision["executable"]:
                executable_count += 1
            if ai_decision["requiresParameters"]:
                parameter_needed += 1

        group_id, group_type = group_descriptor(issue)
        group = grouped.setdefault(
            group_id,
            {
                "groupId": group_id,
                "groupType": group_type,
                "designator": issue_designator(issue),
                "net": issue_net(issue),
                "issues": [],
            },
        )
        group["issues"].append(entry)

    groups = list(grouped.values())
    for group in groups:
        group["issueCount"] = len(group["issues"])
        group["missingDecisionIssueIds"] = [
            issue["issueId"]
            for issue in group["issues"]
            if issue["missingAiDecision"]
        ]
        group["executableRecommendations"] = [
            {
                "issueId": issue["issueId"],
                "code": issue["code"],
                "designator": issue["designator"],
                "net": issue["net"],
                "action": issue["aiDecision"]["action"],
                "candidateId": issue["aiDecision"]["candidateId"],
                "riskLevel": issue["aiDecision"]["riskLevel"],
                "confidence": issue["aiDecision"]["confidence"],
                "requiresParameters": issue["aiDecision"][
                    "requiresParameters"
                ],
            }
            for issue in group["issues"]
            if issue.get("aiDecision")
            and issue["aiDecision"].get("executable")
        ]
        group["recommendations"] = [
            {
                "issueId": issue["issueId"],
                "code": issue["code"],
                "designator": issue["designator"],
                "net": issue["net"],
                "action": issue["aiDecision"]["action"],
                "candidateId": issue["aiDecision"]["candidateId"],
                "riskLevel": issue["aiDecision"]["riskLevel"],
                "confidence": issue["aiDecision"]["confidence"],
                "executable": issue["aiDecision"]["executable"],
                "requiresParameters": issue["aiDecision"][
                    "requiresParameters"
                ],
            }
            for issue in group["issues"]
            if issue.get("aiDecision")
        ]
        group["requiresHumanApproval"] = True

    conflicts = find_conflicts(groups)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "mode": "read-only",
        "executionAllowed": False,
        "generatedAtUnix": int(time.time()),
        "summary": {
            "issueCount": sum(
                group["issueCount"] for group in groups
            ),
            "groupCount": len(groups),
            "withAiDecision": with_decision,
            "missingAiDecision": missing_decision,
            "executableRecommendations": executable_count,
            "recommendationsRequiringParameters": parameter_needed,
            "conflictCount": len(conflicts),
        },
        "groups": groups,
        "conflicts": conflicts,
        "notes": [
            "Plan is read-only and does not execute any EDA change.",
            "Every executable action still requires policy validation "
            "and explicit human approval.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a read-only EDA agent plan"
    )
    parser.add_argument("--run-dir", default="")
    parser.add_argument("--detect-file", default="")
    parser.add_argument("--decision-dir", default="")
    parser.add_argument("--filter-file", default="")
    parser.add_argument("--output", default="")
    parser.add_argument("--max-issues", type=int, default=200)
    args = parser.parse_args()

    run_dir = Path(args.run_dir).resolve() if args.run_dir else None
    if args.detect_file:
        detect_path = Path(args.detect_file).resolve()
    elif run_dir is not None:
        detect_path = find_detect_artifact(run_dir)
    else:
        parser.error("--run-dir or --detect-file is required")

    if args.decision_dir:
        decision_dir: Path | None = Path(
            args.decision_dir
        ).resolve()
    elif run_dir is not None:
        decision_dir = run_dir.parent / "ai-decisions"
    else:
        decision_dir = None

    detect = load_json(detect_path)
    if not isinstance(detect, dict):
        raise ValueError("detect artifact must be a JSON object")
    filter_fingerprints: set[str] = set()
    filter_issue_ids: set[str] = set()
    if args.filter_file:
        filter_data = load_json(Path(args.filter_file).resolve())
        if isinstance(filter_data, dict):
            filter_data = filter_data.get("issues", [])
        if not isinstance(filter_data, list):
            raise ValueError("filter file must contain a JSON array")
        for item in filter_data:
            if isinstance(item, str) and item:
                filter_fingerprints.add(item)
            elif isinstance(item, dict):
                fingerprint = str(item.get("fingerprint") or "")
                issue_id = str(item.get("issueId") or "")
                if fingerprint:
                    filter_fingerprints.add(fingerprint)
                if issue_id:
                    filter_issue_ids.add(issue_id)
    plan = build_agent_plan(
        detect,
        decision_dir,
        args.max_issues,
        filter_fingerprints=filter_fingerprints,
        filter_issue_ids=filter_issue_ids,
    )
    output = json.dumps(plan, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(output + "\n", encoding="utf-8")
    else:
        print(output)


if __name__ == "__main__":
    main()
