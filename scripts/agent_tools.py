#!/usr/bin/env python3
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_context
import contracts


class ReadOnlyToolError(ValueError):
    pass


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _integer_argument(
    arguments: dict[str, Any],
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    value = arguments.get(name, default)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ReadOnlyToolError(f"{name} must be an integer")
    if value < minimum or value > maximum:
        raise ReadOnlyToolError(
            f"{name} must be between {minimum} and {maximum}"
        )
    return value


def _string_argument(
    arguments: dict[str, Any],
    name: str,
    *,
    required: bool = False,
) -> str:
    value = arguments.get(name, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ReadOnlyToolError(f"{name} must be a string")
    value = value.strip()
    if required and not value:
        raise ReadOnlyToolError(f"{name} is required")
    return value


class AgentToolbox:
    def __init__(
        self,
        detect: dict[str, Any],
        *,
        context: dict[str, Any] | None = None,
        history_dir: str | Path | None = None,
        rules: dict[str, Any] | None = None,
    ) -> None:
        if not isinstance(detect, dict):
            raise ReadOnlyToolError("detect must be a JSON object")

        catalog = contracts.load_agent_tools()
        catalog_errors = contracts.validate_contract(
            "agent-tools",
            catalog,
        )
        if catalog_errors:
            raise ReadOnlyToolError(
                "invalid agent tool catalog: " + "; ".join(catalog_errors)
            )

        self.detect = detect
        self.context = context if isinstance(context, dict) else {}
        self.history_dir = (
            Path(history_dir).expanduser().resolve()
            if history_dir
            else None
        )
        self.rules = rules if isinstance(rules, dict) else None
        self.tool_specs = {
            str(tool["name"]): tool
            for tool in catalog["tools"]
        }
        self.trace: list[dict[str, Any]] = []
        self._sequence = 0

        issues = detect.get("issues")
        self.issues = [
            issue for issue in issues if isinstance(issue, dict)
        ] if isinstance(issues, list) else []

        components = detect.get("components")
        self.components = [
            item for item in components if isinstance(item, dict)
        ] if isinstance(components, list) else []

        design = detect.get("design")
        self.design = design if isinstance(design, dict) else {}
        self.pin_net_map = agent_context.build_pin_net_map(
            self.design
        )

        self._issue_rows: list[tuple[str, dict[str, Any]]] = []
        self._issues_by_id: dict[str, dict[str, Any]] = {}
        for index, issue in enumerate(self.issues):
            issue_id = str(
                issue.get("issueId")
                or issue.get("fingerprint")
                or f"issue-{index + 1}"
            )
            self._issue_rows.append((issue_id, issue))
            self._issues_by_id.setdefault(issue_id, issue)

        self._dispatch = {
            "project_summary": self._project_summary,
            "list_issues": self._list_issues,
            "get_issue": self._get_issue,
            "get_drc_evidence": self._get_drc_evidence,
            "inspect_component": self._inspect_component,
            "query_net": self._query_net,
            "related_issues": self._related_issues,
            "similar_history": self._similar_history,
            "search_rules": self._search_rules,
        }

    def available_tools(self) -> list[dict[str, Any]]:
        return [
            self.tool_specs[name]
            for name in self._dispatch
        ]

    def _issue_summary(
        self,
        issue_id: str,
        issue: dict[str, Any],
    ) -> dict[str, Any]:
        policy = issue.get("policy")
        policy = policy if isinstance(policy, dict) else {}
        return {
            "issueId": issue_id,
            "code": str(issue.get("code") or ""),
            "designator": str(issue.get("designator") or ""),
            "net": str(issue.get("net") or ""),
            "fingerprint": str(issue.get("fingerprint") or ""),
            "policyLevel": str(policy.get("level") or ""),
            "allowedActions": policy.get("allowedActions", []),
            "message": str(
                issue.get("message")
                or issue.get("description")
                or ""
            ),
        }

    def _get_issue_or_raise(self, issue_id: str) -> dict[str, Any]:
        issue = self._issues_by_id.get(issue_id)
        if issue is None:
            raise ReadOnlyToolError(f"issue not found: {issue_id}")
        return issue

    def _component_for_designator(
        self,
        designator: str,
    ) -> dict[str, Any]:
        wanted = designator.strip().casefold()
        for component in self.components:
            if str(component.get("designator") or "").strip().casefold() == wanted:
                return component
        raise ReadOnlyToolError(
            f"component not found: {designator}"
        )

    def _issues_for_designator(
        self,
        designator: str,
    ) -> list[dict[str, Any]]:
        wanted = designator.casefold()
        result = []
        for issue_id, issue in self._issue_rows:
            if str(issue.get("designator") or "").casefold() == wanted:
                result.append(self._issue_summary(issue_id, issue))
        return result

    def _evidence_for_issue(
        self,
        issue_id: str,
        issue: dict[str, Any],
    ) -> dict[str, Any]:
        code = str(issue.get("code") or "UNKNOWN")
        designator = str(issue.get("designator") or "").strip()
        net_name = str(issue.get("net") or "").strip()
        targets: list[dict[str, Any]] = []

        if designator:
            targets.append({
                "kind": "component",
                "id": designator,
                "designator": designator,
            })
        if net_name:
            targets.append({"kind": "net", "id": net_name})

        primitive_ids = issue.get("primitiveIds")
        if isinstance(primitive_ids, list):
            for primitive_id in primitive_ids:
                if isinstance(primitive_id, str) and primitive_id.strip():
                    targets.append({
                        "kind": "unknown",
                        "id": primitive_id.strip(),
                    })

        if not targets:
            targets.append({"kind": "unknown", "id": issue_id})

        observed = issue.get("observedAtUnix")
        if not isinstance(observed, int) or isinstance(observed, bool):
            observed = None

        evidence = {
            "schemaVersion": "evidence-v1",
            "evidenceId": f"issue:{issue_id}",
            "source": (
                "pcb"
                if code.upper().startswith("PCB")
                else "drc"
            ),
            "kind": code,
            "summary": str(
                issue.get("message")
                or issue.get("description")
                or code
            ),
            "observedAtUnix": observed,
            "immutable": True,
            "targetRefs": targets,
            "metadata": {"issue": issue},
        }
        if isinstance(issue.get("assetPath"), str):
            evidence["assetPath"] = issue["assetPath"]

        errors = contracts.validate_evidence(evidence)
        if errors:
            raise ReadOnlyToolError(
                "invalid evidence record: " + "; ".join(errors)
            )
        return evidence

    def _project_summary(self, arguments: dict[str, Any]) -> dict[str, Any]:
        del arguments
        code_counts: dict[str, int] = {}
        policy_counts: dict[str, int] = {}
        for _, issue in self._issue_rows:
            code = str(issue.get("code") or "UNKNOWN")
            code_counts[code] = code_counts.get(code, 0) + 1
            policy = issue.get("policy")
            level = (
                str(policy.get("level") or "")
                if isinstance(policy, dict)
                else ""
            )
            if level:
                policy_counts[level] = policy_counts.get(level, 0) + 1

        return {
            "summary": (
                self.detect.get("summary")
                if isinstance(self.detect.get("summary"), dict)
                else {}
            ),
            "issueCount": len(self._issue_rows),
            "componentCount": len(self.components),
            "issueCodeCounts": dict(
                sorted(
                    code_counts.items(),
                    key=lambda item: (-item[1], item[0]),
                )
            ),
            "policyLevelCounts": dict(sorted(policy_counts.items())),
            "project": {
                "path": self.context.get("projectPath", ""),
                "projectId": self.context.get("projectId", ""),
                "schematicName": self.context.get("schematicName", ""),
                "pageName": self.context.get("pageName", ""),
            },
        }

    def _list_issues(self, arguments: dict[str, Any]) -> dict[str, Any]:
        limit = _integer_argument(
            arguments,
            "limit",
            50,
            1,
            200,
        )
        code_filter = _string_argument(arguments, "code").casefold()
        designator_filter = _string_argument(
            arguments,
            "designator",
        ).casefold()
        net_filter = _string_argument(arguments, "net").casefold()
        policy_filter = _string_argument(
            arguments,
            "policyLevel",
        ).casefold()

        matches = []
        for issue_id, issue in self._issue_rows:
            summary = self._issue_summary(issue_id, issue)
            if code_filter and summary["code"].casefold() != code_filter:
                continue
            if (
                designator_filter
                and summary["designator"].casefold()
                != designator_filter
            ):
                continue
            if net_filter and summary["net"].casefold() != net_filter:
                continue
            if (
                policy_filter
                and summary["policyLevel"].casefold()
                != policy_filter
            ):
                continue
            matches.append(summary)
            if len(matches) >= limit:
                break

        return {
            "issues": matches,
            "returned": len(matches),
            "total": len(self._issue_rows),
            "truncated": len(matches) >= limit,
        }

    def _get_issue(self, arguments: dict[str, Any]) -> dict[str, Any]:
        issue_id = _string_argument(
            arguments,
            "issueId",
            required=True,
        )
        issue = self._get_issue_or_raise(issue_id)
        return {
            "issue": issue,
            "evidence": [
                self._evidence_for_issue(issue_id, issue)
            ],
        }

    def _get_drc_evidence(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        issue_id = _string_argument(
            arguments,
            "issueId",
            required=True,
        )
        issue = self._get_issue_or_raise(issue_id)
        return {
            "issueId": issue_id,
            "evidence": [
                self._evidence_for_issue(issue_id, issue)
            ],
        }

    def _inspect_component(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        designator = _string_argument(
            arguments,
            "designator",
            required=True,
        )
        component = self._component_for_designator(designator)
        compact = agent_context.compact_component(
            component,
            self.pin_net_map,
        )
        return {
            "component": compact,
            "issues": self._issues_for_designator(designator),
            "pinCount": len(component.get("pins") or []),
        }

    def _net_members(
        self,
        net_name: str,
    ) -> list[dict[str, Any]]:
        net_members = self.design.get("netMembers")
        if not isinstance(net_members, dict):
            return []
        if net_name in net_members:
            value = net_members[net_name]
            return value if isinstance(value, list) else []
        wanted = net_name.casefold()
        for name, members in net_members.items():
            if str(name).casefold() == wanted:
                return members if isinstance(members, list) else []
        raise ReadOnlyToolError(f"net not found: {net_name}")

    def _query_net(self, arguments: dict[str, Any]) -> dict[str, Any]:
        net_name = _string_argument(
            arguments,
            "net",
            required=True,
        )
        limit = _integer_argument(
            arguments,
            "limit",
            50,
            1,
            200,
        )
        members = self._net_members(net_name)
        member_designators = {
            str(member.get("designator") or "").casefold()
            for member in members
            if isinstance(member, dict)
            and member.get("designator")
        }

        related_ranked = []
        wanted = net_name.casefold()
        for issue_id, issue in self._issue_rows:
            issue_net = str(issue.get("net") or "").casefold()
            issue_designator = str(
                issue.get("designator") or ""
            ).casefold()
            if issue_net == wanted:
                priority = 0
            elif issue_designator in member_designators:
                priority = 1
            else:
                continue
            related_ranked.append((
                priority,
                self._issue_summary(issue_id, issue),
            ))

        related_ranked.sort(key=lambda item: item[0])
        related = [
            item[1]
            for item in related_ranked[:limit]
        ]

        return {
            "net": net_name,
            "members": members[:limit],
            "memberCount": len(members),
            "issues": related,
        }

    def _related_issues(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        issue_id = _string_argument(
            arguments,
            "issueId",
            required=True,
        )
        limit = _integer_argument(
            arguments,
            "limit",
            20,
            1,
            100,
        )
        issue = self._get_issue_or_raise(issue_id)
        related = agent_context.related_issues(
            self.issues,
            issue,
            limit,
            focus_net_override=agent_context.issue_net(issue),
        )
        return {"issueId": issue_id, "issues": related}
    def _similar_history(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        issue_id = _string_argument(
            arguments,
            "issueId",
            required=True,
        )
        limit = _integer_argument(
            arguments,
            "limit",
            10,
            1,
            50,
        )
        issue = self._get_issue_or_raise(issue_id)
        if self.history_dir is None:
            return {"issueId": issue_id, "history": []}
        return {
            "issueId": issue_id,
            "history": agent_context.similar_history(
                self.history_dir,
                issue,
                limit,
            ),
        }

    def _search_rules(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        query = _string_argument(arguments, "query").casefold()
        max_results = _integer_argument(
            arguments,
            "maxResults",
            50,
            1,
            200,
        )
        if self.rules is None:
            return {
                "available": False,
                "query": query,
                "matches": [],
            }

        matches: list[dict[str, Any]] = []

        def walk(value: Any, path: str, depth: int) -> None:
            if len(matches) >= max_results or depth > 12:
                return
            if isinstance(value, dict):
                for key in sorted(value):
                    walk(
                        value[key],
                        f"{path}.{key}" if path else str(key),
                        depth + 1,
                    )
                return
            if isinstance(value, list):
                for index, item in enumerate(value):
                    walk(
                        item,
                        f"{path}[{index}]",
                        depth + 1,
                    )
                return

            haystack = f"{path} {value}".casefold()
            if not query or query in haystack:
                matches.append({"path": path, "value": value})

        walk(self.rules, "", 0)
        return {
            "available": True,
            "query": query,
            "matches": matches,
            "returned": len(matches),
        }

    def record_rejection(
        self,
        name: str,
        error: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._sequence += 1
        self.trace.append({
            "seq": self._sequence,
            "tool": str(name),
            "arguments": arguments if isinstance(arguments, dict) else {},
            "ok": False,
            "durationMs": 0.0,
            "error": str(error),
        })
        return {
            "ok": False,
            "tool": str(name),
            "readOnly": True,
            "mutation": False,
            "error": str(error),
        }

    def execute(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        trace_arguments = (
            arguments if isinstance(arguments, dict) else {}
        )

        def finish(response: dict[str, Any]) -> dict[str, Any]:
            self._sequence += 1
            self.trace.append({
                "seq": self._sequence,
                "tool": str(name),
                "arguments": trace_arguments,
                "ok": response.get("ok") is True,
                "durationMs": round(
                    (time.perf_counter() - started) * 1000,
                    3,
                ),
            })
            return response

        if not isinstance(name, str) or name not in self._dispatch:
            return finish({
                "ok": False,
                "tool": str(name),
                "readOnly": True,
                "mutation": False,
                "error": f"unknown or forbidden tool: {name}",
            })

        spec = self.tool_specs[name]
        if spec.get("access") != "read" or spec.get("mutation") is not False:
            return finish({
                "ok": False,
                "tool": name,
                "readOnly": True,
                "mutation": False,
                "error": "tool is not read-only",
            })

        args = arguments if arguments is not None else {}
        if not isinstance(args, dict):
            return finish({
                "ok": False,
                "tool": name,
                "readOnly": True,
                "mutation": False,
                "error": "tool arguments must be an object",
            })

        properties = spec.get("parameters", {}).get("properties", {})
        unexpected = sorted(set(args) - set(properties))
        if unexpected:
            return finish({
                "ok": False,
                "tool": name,
                "readOnly": True,
                "mutation": False,
                "error": "unexpected arguments: " + ", ".join(unexpected),
            })

        try:
            result = self._dispatch[name](args)
            response = {
                "ok": True,
                "tool": name,
                "readOnly": True,
                "mutation": False,
                "result": result,
            }
        except (ReadOnlyToolError, ValueError, KeyError) as error:
            response = {
                "ok": False,
                "tool": name,
                "readOnly": True,
                "mutation": False,
                "error": str(error),
            }
        return finish(response)
