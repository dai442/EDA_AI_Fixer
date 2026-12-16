#!/usr/bin/env python3
"""Build a compact, read-only context pack for an EDA repair agent."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "agent-context-v1"

COMPONENT_PROPERTY_KEYS = (
    "Designator",
    "Name",
    "Value",
    "Manufacturer",
    "Manufacturer Part",
    "Supplier",
    "Supplier Part",
    "Footprint",
    "Description",
    "Unique ID",
)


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


def first_nonempty(*values: Any) -> Any:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
        if value not in (None, "", [], {}):
            return value
    return None


def issue_evidence(issue: dict[str, Any]) -> dict[str, Any]:
    evidence = issue.get("evidence")
    return evidence if isinstance(evidence, dict) else {}


def issue_designator(issue: dict[str, Any]) -> str:
    evidence = issue_evidence(issue)
    return str(
        first_nonempty(
            issue.get("designator"),
            evidence.get("designator"),
            evidence.get("reference"),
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


def issue_component_ids(issue: dict[str, Any]) -> set[str]:
    result: set[str] = set()
    primitive_ids = issue.get("primitiveIds")
    if isinstance(primitive_ids, list):
        for value in primitive_ids:
            if isinstance(value, str) and "-" in value:
                result.add(value.split("-", 1)[0])
    evidence = issue_evidence(issue)
    for key in ("primitiveId", "componentId", "pinId"):
        value = evidence.get(key)
        if isinstance(value, str) and value:
            result.add(
                value.split("-", 1)[0] if "-" in value else value
            )
    return result


def issue_fingerprint(issue: dict[str, Any]) -> str:
    return str(issue.get("fingerprint") or "")


def issue_id(issue: dict[str, Any]) -> str:
    return str(issue.get("issueId") or "")


def compact_issue(issue: dict[str, Any]) -> dict[str, Any]:
    evidence = issue_evidence(issue)
    compact: dict[str, Any] = {
        "issueId": issue.get("issueId", ""),
        "code": issue.get("code", ""),
        "rule": issue.get("rule", ""),
        "source": issue.get("source", ""),
        "designator": issue_designator(issue),
        "net": issue_net(issue),
        "severity": issue.get("severity", ""),
        "message": issue.get("message", ""),
        "fingerprint": issue_fingerprint(issue),
        "primitiveIds": list(issue.get("primitiveIds") or [])[:12],
    }
    if issue.get("policy"):
        compact["policy"] = issue["policy"]
    if issue.get("pcbName"):
        compact["pcbName"] = issue["pcbName"]
    if issue.get("pcbUuid"):
        compact["pcbUuid"] = issue["pcbUuid"]
    if issue.get("pcbScope"):
        compact["pcbScope"] = issue["pcbScope"]
    selected_evidence = {
        key: value
        for key, value in evidence.items()
        if key
        in {
            "component",
            "componentName",
            "designator",
            "pinNumber",
            "pinType",
            "pinId",
            "net",
            "currentNet",
            "powerNet",
            "rule",
            "distanceMm",
            "x",
            "y",
        }
    }
    if selected_evidence:
        compact["evidence"] = selected_evidence
    return compact


def find_component(
    components: list[Any],
    issue: dict[str, Any],
) -> dict[str, Any] | None:
    designator = issue_designator(issue)
    component_ids = issue_component_ids(issue)
    exact: dict[str, Any] | None = None
    by_id: dict[str, Any] | None = None
    for component in components:
        if not isinstance(component, dict):
            continue
        primitive_id = str(component.get("primitiveId") or "")
        component_designator = str(component.get("designator") or "")
        if primitive_id and primitive_id in component_ids:
            by_id = component
            if not designator or component_designator == designator:
                return component
        if designator and component_designator == designator and exact is None:
            exact = component
    return by_id or exact


def pin_net_key(designator: str, pin_number: str) -> str:
    return f"{designator}|{pin_number}"


def build_pin_net_map(design: dict[str, Any]) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    net_members = design.get("netMembers")
    if not isinstance(net_members, dict):
        return result
    for net, members in net_members.items():
        if not isinstance(net, str) or not isinstance(members, list):
            continue
        for member in members:
            if not isinstance(member, dict):
                continue
            designator = str(member.get("designator") or "")
            pin_number = str(member.get("pinNumber") or "")
            if not designator or not pin_number:
                continue
            key = pin_net_key(designator, pin_number)
            nets = result.setdefault(key, [])
            if net not in nets:
                nets.append(net)
    return result


def compact_component(
    component: dict[str, Any],
    pin_net_map: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    properties = component.get("properties")
    selected_properties: dict[str, Any] = {}
    if isinstance(properties, dict):
        for key in COMPONENT_PROPERTY_KEYS:
            if key in properties:
                selected_properties[key] = properties[key]

    compact_pins: list[dict[str, Any]] = []
    pins = component.get("pins")
    if isinstance(pins, list):
        for pin in pins[:128]:
            if not isinstance(pin, dict):
                continue
            pin_number = str(pin.get("pinNumber") or "")
            connected_nets = []
            if pin_net_map and component.get("designator") and pin_number:
                connected_nets = pin_net_map.get(
                    pin_net_key(
                        str(component["designator"]), pin_number
                    ),
                    [],
                )
            compact_pins.append(
                {
                    "pinNumber": pin_number,
                    "pinId": pin.get("pinId", ""),
                    "pinType": pin.get("pinType", ""),
                    "noConnected": bool(pin.get("noConnected", False)),
                    "connectedNets": connected_nets[:8],
                    "x": pin.get("x"),
                    "y": pin.get("y"),
                }
            )

    return {
        "designator": component.get("designator", ""),
        "primitiveId": component.get("primitiveId", ""),
        "componentName": component.get("componentName", ""),
        "value": component.get("value", ""),
        "detailOk": bool(component.get("detailOk", False)),
        "properties": selected_properties,
        "pins": compact_pins,
        "pinCount": len(pins) if isinstance(pins, list) else 0,
    }


def related_issues(
    issues: list[Any],
    focus: dict[str, Any],
    limit: int,
    focus_net_override: str = "",
) -> list[dict[str, Any]]:
    focus_designator = issue_designator(focus)
    focus_net = focus_net_override or issue_net(focus)
    focus_component_ids = issue_component_ids(focus)
    focus_fingerprint = issue_fingerprint(focus)
    focus_id = issue_id(focus)

    matches: list[tuple[int, int, dict[str, Any]]] = []
    for index, candidate in enumerate(issues):
        if not isinstance(candidate, dict):
            continue
        if (
            focus_fingerprint
            and issue_fingerprint(candidate) == focus_fingerprint
        ) or (focus_id and issue_id(candidate) == focus_id):
            continue
        reasons: list[str] = []
        if (
            focus_designator
            and issue_designator(candidate) == focus_designator
        ):
            reasons.append("same_designator")
        if focus_component_ids and (
            issue_component_ids(candidate) & focus_component_ids
        ):
            reasons.append("same_component")
        if focus_net and issue_net(candidate) == focus_net:
            reasons.append("same_net")
        if not reasons:
            continue
        item = compact_issue(candidate)
        item["relationReasons"] = reasons
        matches.append((len(reasons), -index, item))

    matches.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    return [entry[2] for entry in matches[:limit]]


def focus_pin_number(
    focus: dict[str, Any],
    component: dict[str, Any] | None,
) -> str:
    evidence = issue_evidence(focus)
    pin_number = first_nonempty(
        evidence.get("pinNumber"),
        evidence.get("pin"),
    )
    if pin_number:
        return str(pin_number)
    if not component:
        return ""
    primitive_ids = focus.get("primitiveIds")
    if not isinstance(primitive_ids, list):
        return ""
    pins = component.get("pins")
    if not isinstance(pins, list):
        return ""
    wanted = {value for value in primitive_ids if isinstance(value, str)}
    for pin in pins:
        if isinstance(pin, dict) and pin.get("pinId") in wanted:
            return str(pin.get("pinNumber") or "")
    return ""


def resolve_focus_net(
    focus: dict[str, Any],
    designator: str,
    pin_number: str,
    pin_net_map: dict[str, list[str]],
) -> tuple[str, str, list[str]]:
    explicit = issue_net(focus)
    if explicit:
        return explicit, "issue", pin_net_map.get(
            pin_net_key(designator, pin_number), []
        )
    if designator and pin_number:
        nets = pin_net_map.get(
            pin_net_key(designator, pin_number), []
        )
        if len(nets) == 1:
            return nets[0], "netlist", nets
        return "", "none", nets
    return "", "none", []


def build_net_context(
    design: dict[str, Any],
    net: str,
    source: str,
    focus_designator: str,
    focus_pin_number: str,
    connected_nets: list[str],
    max_members: int = 32,
    max_neighbors: int = 16,
) -> dict[str, Any]:
    net_members = design.get("netMembers")
    raw_members = (
        net_members.get(net)
        if isinstance(net_members, dict) and net
        else None
    )
    if not isinstance(raw_members, list):
        raw_members = []

    members: list[dict[str, Any]] = []
    neighbor_map: dict[str, dict[str, Any]] = {}
    for member in raw_members:
        if not isinstance(member, dict):
            continue
        designator = str(member.get("designator") or "")
        pin_number = str(member.get("pinNumber") or "")
        compact = {
            "designator": designator,
            "componentName": str(
                member.get("componentName") or ""
            ),
            "pinNumber": pin_number,
            "pinType": str(member.get("pinType") or ""),
        }
        if len(members) < max_members:
            members.append(compact)
        if not designator or designator == focus_designator:
            continue
        neighbor = neighbor_map.setdefault(
            designator,
            {
                "designator": designator,
                "componentName": compact["componentName"],
                "pinNumbers": [],
            },
        )
        if (
            pin_number
            and pin_number not in neighbor["pinNumbers"]
            and len(neighbor["pinNumbers"]) < 12
        ):
            neighbor["pinNumbers"].append(pin_number)

    power_nets = design.get("powerNets")
    ground_nets = design.get("groundNets")
    is_power = isinstance(power_nets, list) and net in power_nets
    is_ground = isinstance(ground_nets, list) and net in ground_nets
    return {
        "net": net,
        "source": source,
        "isPowerNet": is_power,
        "isGroundNet": is_ground,
        "memberCount": len(raw_members),
        "members": members,
        "membersTruncated": len(raw_members) > max_members,
        "neighborComponentCount": len(neighbor_map),
        "neighborComponents": list(neighbor_map.values())[:max_neighbors],
        "focusPin": {
            "designator": focus_designator,
            "pinNumber": focus_pin_number,
            "connectedNets": connected_nets,
        },
    }


def normalize_history_record(
    record: dict[str, Any],
    filename: str,
) -> dict[str, Any]:
    issue = record.get("issue")
    if not isinstance(issue, dict):
        issue = record
    selected = record.get("selectedCandidate")
    if not isinstance(selected, dict):
        selected = {}
    selected_action = first_nonempty(
        selected.get("action"),
        record.get("selectedAction"),
        record.get("action"),
    )
    return {
        "recordId": record.get("recordId") or Path(filename).stem,
        "createdAtUnix": record.get("createdAtUnix"),
        "code": issue.get("code", ""),
        "designator": issue.get("designator", ""),
        "fingerprint": issue.get("fingerprint", ""),
        "pcbName": issue.get("pcbName", ""),
        "selectedAction": selected_action or "",
        "selectedCandidateId": record.get("selectedCandidateId", ""),
        "status": record.get("status", ""),
        "executionPerformed": bool(
            record.get("executionPerformed", False)
        ),
        "parameters": record.get("parameters") or {},
    }


def similar_history(
    history_dir: Path | None,
    focus: dict[str, Any],
    limit: int,
) -> list[dict[str, Any]]:
    if history_dir is None or not history_dir.is_dir():
        return []

    focus_code = str(focus.get("code") or "")
    focus_designator = issue_designator(focus)
    focus_fingerprint = issue_fingerprint(focus)
    focus_pcb = str(focus.get("pcbName") or "")
    ranked: list[tuple[int, float, dict[str, Any]]] = []

    for path in history_dir.glob("*.json"):
        try:
            record = load_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        normalized = normalize_history_record(record, path.name)
        if normalized["status"] == "suggested":
            continue
        score = 0
        if focus_fingerprint and (
            normalized["fingerprint"] == focus_fingerprint
        ):
            score += 8
        if focus_code and normalized["code"] == focus_code:
            score += 4
        if focus_designator and (
            normalized["designator"] == focus_designator
        ):
            score += 3
        if focus_pcb and normalized["pcbName"] == focus_pcb:
            score += 1
        if score == 0:
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        ranked.append((score, mtime, normalized))

    ranked.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    return [entry[2] for entry in ranked[:limit]]


def build_context_pack(
    detect: dict[str, Any],
    context: dict[str, Any] | None,
    focus_issue: dict[str, Any],
    history_dir: Path | None,
    max_related: int,
    max_history: int,
) -> dict[str, Any]:
    if not isinstance(focus_issue, dict):
        raise ValueError("focus issue must be a JSON object")

    issues = detect.get("issues")
    if not isinstance(issues, list):
        issues = []
    components = detect.get("components")
    if not isinstance(components, list):
        components = []

    component = find_component(components, focus_issue)
    design = detect.get("design")
    if not isinstance(design, dict):
        design = {}
    pin_net_map = build_pin_net_map(design)
    focus_designator = issue_designator(focus_issue)
    focus_pin = focus_pin_number(focus_issue, component)
    focus_net, focus_net_source, connected_nets = resolve_focus_net(
        focus_issue,
        focus_designator,
        focus_pin,
        pin_net_map,
    )
    related = related_issues(
        issues,
        focus_issue,
        max_related,
        focus_net_override=focus_net,
    )
    history = similar_history(history_dir, focus_issue, max_history)

    summary = detect.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    code_counts: dict[str, int] = {}
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        code = str(issue.get("code") or "UNKNOWN")
        code_counts[code] = code_counts.get(code, 0) + 1

    context = context if isinstance(context, dict) else {}
    available = context.get("available")
    if not isinstance(available, list):
        available = []

    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAtUnix": int(time.time()),
        "project": {
            "path": context.get("projectPath", ""),
            "projectId": context.get("projectId", ""),
            "schematicName": context.get("schematicName", ""),
            "pageName": context.get("pageName", ""),
            "availableSchematics": available[:16],
            "summary": summary,
            "issueCodeCounts": dict(
                sorted(
                    code_counts.items(),
                    key=lambda item: (-item[1], item[0]),
                )
            ),
        },
        "focusIssue": focus_issue,
        "componentContext": (
            compact_component(component, pin_net_map)
            if component
            else None
        ),
        "netContext": {
            **build_net_context(
                design,
                focus_net,
                focus_net_source,
                focus_designator,
                focus_pin,
                connected_nets,
            ),
            "relatedIssueCount": len(related),
        },
        "relatedIssues": related,
        "similarHistory": history,
        "limits": {
            "relatedIssues": max_related,
            "similarHistory": max_history,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a read-only EDA agent context pack"
    )
    parser.add_argument("--run-dir", default="")
    parser.add_argument("--detect-file", default="")
    parser.add_argument("--context-file", default="")
    parser.add_argument("--issue-file", required=True)
    parser.add_argument("--history-dir", default="")
    parser.add_argument("--max-related", type=int, default=12)
    parser.add_argument("--max-history", type=int, default=5)
    args = parser.parse_args()

    run_dir = Path(args.run_dir).resolve() if args.run_dir else None
    if args.detect_file:
        detect_path = Path(args.detect_file).resolve()
    elif run_dir is not None:
        detect_path = find_detect_artifact(run_dir)
    else:
        parser.error("--run-dir or --detect-file is required")

    if args.context_file:
        context_path: Path | None = Path(args.context_file).resolve()
    elif run_dir is not None:
        candidate = run_dir / "context.json"
        context_path = candidate if candidate.is_file() else None
    else:
        context_path = None

    if args.history_dir:
        history_dir: Path | None = Path(args.history_dir).resolve()
    elif run_dir is not None:
        history_dir = run_dir.parent / "ai-decisions"
    else:
        history_dir = None

    detect = load_json(detect_path)
    context = load_json(context_path) if context_path else None
    focus_issue = load_json(Path(args.issue_file).resolve())
    if not isinstance(detect, dict):
        raise ValueError("detect artifact must be a JSON object")

    pack = build_context_pack(
        detect,
        context if isinstance(context, dict) else None,
        focus_issue,
        history_dir,
        max(0, args.max_related),
        max(0, args.max_history),
    )
    print(json.dumps(pack, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
