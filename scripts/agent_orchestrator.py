#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_tools
import contracts


SYSTEM_PROMPT = """You are the read-only EDA diagnosis planning agent.

Rules:
- You may only call the provided read-only tools.
- You cannot edit project files, approve, execute, or roll back changes.
- Use tools to collect real evidence before proposing an executable action.
- Start with list_issues. Do not call get_issue for every detected issue.
- Deeply inspect at most the three highest-risk issues; summarize the rest from list_issues.
- Batch independent read-only tool calls in the same assistant turn when supported.
- Reserve the last available turn for the final model-proposal-v1 JSON object.
- Write diagnosis, assumptions, uncertainties, and action rationales in Simplified Chinese.
- Every action must reference evidence IDs actually returned by a tool.
- Use exact evidenceId values returned by tool results. Never use issueId, componentId, net name, file path, or a guessed ID as evidenceId.
- Prefer abstain or need_more_evidence when evidence is insufficient.
- Final answer must be one JSON object only, with schemaVersion model-proposal-v1.
- executionAllowed must be false and requiresHumanApproval must be true.

Final object shape:
{
  "schemaVersion": "model-proposal-v1",
  "diagnosis": {
    "outcome": "propose|abstain|need_more_evidence",
    "rootCause": "string",
    "evidenceIds": ["evidence id"],
    "assumptions": ["string"],
    "uncertainties": ["string"],
    "confidence": 0.0
  },
  "actions": [
    {
      "actionId": "string",
      "issueId": "string",
      "action": "connect_pin|set_no_connect|set_property|rename_designator|remove_dangling_wire|manual_review",
      "targets": [{"kind": "component|pin|net|wire|pcb|rule|file|unknown", "id": "string"}],
      "parameters": {},
      "policyLevel": "auto|confirm|suggest|refuse",
      "confidence": 0.0,
      "riskScore": 0,
      "reversible": true,
      "requiresHumanApproval": true,
      "evidenceIds": ["evidence id"],
      "assumptions": [],
      "uncertainties": [],
      "verificationExpectation": ["string"]
    }
  ]
}
"""


FINALIZATION_PROMPT = (
    "The read-only tool budget is now exhausted. Do not request more tools. "
    "Return one model-proposal-v1 JSON object using only evidence already observed. "
    "If evidence is insufficient, set diagnosis.outcome to abstain or need_more_evidence. "
    "Write diagnosis.rootCause, assumptions, and uncertainties in Simplified Chinese."
)


class ModelTransportError(RuntimeError):
    pass


class HttpJsonTransport:
    def __init__(self, timeout_seconds: float = 90.0) -> None:
        self.timeout_seconds = timeout_seconds

    def __call__(
        self,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any],
    ) -> dict[str, Any]:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = Request(
            url,
            data=payload,
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(
                request,
                timeout=self.timeout_seconds,
            ) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            raise ModelTransportError(
                f"HTTP {error.code}: {detail[:500]}"
            ) from error
        except URLError as error:
            raise ModelTransportError(
                f"HTTP request failed: {error.reason}"
            ) from error
        except OSError as error:
            raise ModelTransportError(
                f"HTTP request failed: {error}"
            ) from error

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ModelTransportError(
                f"model response is not JSON: {error}"
            ) from error
        if not isinstance(parsed, dict):
            raise ModelTransportError(
                "model response must be a JSON object"
            )
        return parsed


def default_model_config() -> dict[str, Any]:
    return {
        "name": os.environ.get("EDA_LLM_NAME", "deepseek"),
        "baseUrl": os.environ.get(
            "EDA_LLM_BASE_URL",
            "https://api.deepseek.com",
        ),
        "model": os.environ.get(
            "EDA_LLM_MODEL",
            "deepseek-flash",
        ),
        "apiKeyEnv": os.environ.get(
            "EDA_LLM_API_KEY_ENV",
            "DEEPSEEK_API_KEY",
        ),
    }


def load_model_configs(
    path: str | Path | None = None,
) -> list[dict[str, Any]]:
    selected = (
        Path(path)
        if path
        else Path(
            os.environ.get(
                "EDA_MODELS_FILE",
                str(ROOT / "models.json"),
            )
        )
    )
    if not selected.is_file():
        return [default_model_config()]

    document = json.loads(selected.read_text(encoding="utf-8"))
    models = document.get("models")
    if not isinstance(models, list) or not models:
        raise ValueError("models file has no models array")

    normalized: list[dict[str, Any]] = []
    for item in models:
        if not isinstance(item, dict):
            continue
        model = {
            "name": str(item.get("name") or "").strip(),
            "baseUrl": str(item.get("baseUrl") or "").strip(),
            "model": str(item.get("model") or "").strip(),
            "apiKeyEnv": str(item.get("apiKeyEnv") or "").strip(),
            "provider": str(item.get("provider") or "").strip(),
        }
        if not all(
            model[key]
            for key in ("name", "baseUrl", "model", "apiKeyEnv")
        ):
            raise ValueError(
                "each model requires name, baseUrl, model, apiKeyEnv"
            )
        normalized.append(model)

    if not normalized:
        raise ValueError("models file has no valid model entry")
    return normalized


def select_model(
    models: list[dict[str, Any]],
    name: str = "",
) -> dict[str, Any]:
    if not name:
        return models[0]
    for model in models:
        if model["name"] == name:
            return model
    raise ValueError(f"unknown model: {name}")


def _collect_evidence_ids(
    value: Any,
    found: set[str],
) -> None:
    if isinstance(value, dict):
        if (
            value.get("schemaVersion") == "evidence-v1"
            and isinstance(value.get("evidenceId"), str)
            and value["evidenceId"]
        ):
            found.add(value["evidenceId"])
        for child in value.values():
            _collect_evidence_ids(child, found)
    elif isinstance(value, list):
        for child in value:
            _collect_evidence_ids(child, found)


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts)
    return ""


def _extract_json_object(content: Any) -> dict[str, Any] | None:
    text = _extract_content_text(content).strip()
    if not text:
        return None
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for index, character in enumerate(text):
        if character != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


class AgentOrchestrator:
    def __init__(
        self,
        toolbox: agent_tools.AgentToolbox,
        model_config: dict[str, Any],
        *,
        api_key: str | None = None,
        transport: Callable[
            [str, dict[str, str], dict[str, Any]],
            dict[str, Any],
        ]
        | None = None,
        max_tool_rounds: int = 6,
        timeout_seconds: float = 90.0,
        temperature: float = 0.0,
    ) -> None:
        self.toolbox = toolbox
        self.model_config = dict(model_config)
        self.model_name = str(
            self.model_config.get("model") or ""
        ).strip()
        self.model_alias = str(
            self.model_config.get("name") or self.model_name
        ).strip()
        self.base_url = str(
            self.model_config.get("baseUrl") or ""
        ).strip().rstrip("/")
        self.api_key_env = str(
            self.model_config.get("apiKeyEnv") or ""
        ).strip()

        if not self.model_name or not self.base_url or not self.api_key_env:
            raise ValueError(
                "model config requires model, baseUrl and apiKeyEnv"
            )

        self.api_key = (
            api_key
            if api_key is not None
            else os.environ.get(self.api_key_env, "")
        )
        self.transport = transport or HttpJsonTransport(
            timeout_seconds=timeout_seconds
        )
        if (
            not isinstance(max_tool_rounds, int)
            or isinstance(max_tool_rounds, bool)
            or not 1 <= max_tool_rounds <= 12
        ):
            raise ValueError("max_tool_rounds must be between 1 and 12")
        self.max_tool_rounds = max_tool_rounds
        self.temperature = float(temperature)
        self.tool_definitions = [
            {
                "type": "function",
                "function": {
                    "name": spec["name"],
                    "description": spec["description"],
                    "parameters": spec["parameters"],
                },
            }
            for spec in self.toolbox.available_tools()
        ]

    @property
    def provider(self) -> str:
        configured = str(
            self.model_config.get("provider") or ""
        ).strip()
        if configured:
            return configured
        hostname = urlsplit(self.base_url).hostname
        return hostname or self.model_alias or "unknown"

    @property
    def endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return self.base_url + "/chat/completions"

    def _initial_messages(
        self,
        objective: str,
        focus_issue_id: str | None,
    ) -> list[dict[str, Any]]:
        summary = self.toolbox.detect.get("summary")
        if not isinstance(summary, dict):
            summary = {}
        project = {
            "projectPath": self.toolbox.context.get("projectPath", ""),
            "projectId": self.toolbox.context.get("projectId", ""),
            "schematicName": self.toolbox.context.get("schematicName", ""),
            "pageName": self.toolbox.context.get("pageName", ""),
        }
        payload = {
            "objective": objective,
            "focusIssueId": focus_issue_id or "",
            "project": project,
            "detectSummary": summary,
        }
        return [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": json.dumps(
                    payload,
                    ensure_ascii=False,
                ),
            },
        ]

    def _chat(
        self,
        messages: list[dict[str, Any]],
        *,
        allow_tools: bool = True,
    ) -> dict[str, Any]:
        if not self.api_key:
            raise ModelTransportError(
                "API key environment is not set: " + self.api_key_env
            )
        body: dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "temperature": self.temperature,
            "stream": False,
        }
        if allow_tools:
            body["tools"] = self.tool_definitions
            body["tool_choice"] = "auto"
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + self.api_key,
        }
        return self.transport(
            self.endpoint,
            headers,
            body,
        )

    def _response_message(
        self,
        response: dict[str, Any],
    ) -> dict[str, Any]:
        choices = response.get("choices")
        if isinstance(choices, list) and choices:
            first = choices[0]
            if isinstance(first, dict) and isinstance(
                first.get("message"),
                dict,
            ):
                return first["message"]
        if isinstance(response.get("message"), dict):
            return response["message"]
        raise ModelTransportError(
            "model response has no choices[0].message"
        )

    def _normalize_tool_calls(
        self,
        message: dict[str, Any],
    ) -> list[dict[str, Any]]:
        raw_calls = message.get("tool_calls")
        if not isinstance(raw_calls, list):
            legacy = message.get("function_call")
            raw_calls = (
                [{
                    "id": "call-legacy-1",
                    "type": "function",
                    "function": legacy,
                }]
                if isinstance(legacy, dict)
                else []
            )

        normalized = []
        for index, call in enumerate(raw_calls[:8]):
            if not isinstance(call, dict):
                continue
            function = call.get("function")
            if not isinstance(function, dict):
                continue
            name = str(function.get("name") or "")
            arguments = function.get("arguments", {})
            if isinstance(arguments, str):
                argument_text = arguments
            else:
                argument_text = json.dumps(
                    arguments,
                    ensure_ascii=False,
                )
            normalized.append({
                "id": str(
                    call.get("id")
                    or f"call-{len(normalized) + 1}"
                ),
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": argument_text,
                },
            })
        return normalized

    def _abstain_proposal(
        self,
        reason: str,
    ) -> dict[str, Any]:
        text = str(reason or "agent abstained")[:1000]
        return {
            "schemaVersion": "model-proposal-v1",
            "proposalId": uuid.uuid4().hex,
            "provider": self.provider,
            "model": self.model_name,
            "createdAtUnix": int(time.time()),
            "diagnosis": {
                "outcome": "abstain",
                "rootCause": text,
                "evidenceIds": [],
                "assumptions": [],
                "uncertainties": [text],
                "confidence": 0.0,
            },
            "actions": [],
            "executionAllowed": False,
            "requiresHumanApproval": True,
        }

    def _result(
        self,
        *,
        ok: bool,
        status: str,
        proposal: dict[str, Any],
        errors: list[str],
        rounds: int,
        known_evidence_ids: set[str],
    ) -> dict[str, Any]:
        return {
            "schemaVersion": "agent-run-v1",
            "ok": ok,
            "status": status,
            "rounds": rounds,
            "model": {
                "name": self.model_alias,
                "provider": self.provider,
                "model": self.model_name,
            },
            "toolTrace": list(self.toolbox.trace),
            "knownEvidenceIds": sorted(known_evidence_ids),
            "proposal": proposal,
            "errors": errors,
        }

    def _error_result(
        self,
        reason: str,
        *,
        rounds: int,
        known_evidence_ids: set[str],
    ) -> dict[str, Any]:
        return self._result(
            ok=False,
            status="error",
            proposal=self._abstain_proposal(reason),
            errors=[str(reason)],
            rounds=rounds,
            known_evidence_ids=known_evidence_ids,
        )

    def _finalize_proposal(
        self,
        candidate: dict[str, Any],
        *,
        rounds: int,
        known_evidence_ids: set[str],
    ) -> dict[str, Any]:
        proposal = {
            "schemaVersion": "model-proposal-v1",
            "proposalId": uuid.uuid4().hex,
            "provider": self.provider,
            "model": self.model_name,
            "createdAtUnix": int(time.time()),
            "diagnosis": candidate.get("diagnosis"),
            "actions": candidate.get("actions"),
            "executionAllowed": False,
            "requiresHumanApproval": True,
        }
        if isinstance(candidate.get("rawMetadata"), dict):
            proposal["rawMetadata"] = candidate["rawMetadata"]

        errors = contracts.validate_model_proposal(proposal)
        if errors:
            return self._error_result(
                "invalid model proposal: " + "; ".join(errors),
                rounds=rounds,
                known_evidence_ids=known_evidence_ids,
            )

        diagnosis = proposal["diagnosis"]
        outcome = diagnosis["outcome"]
        if outcome == "propose":
            referenced = set(diagnosis["evidenceIds"])
            for action in proposal["actions"]:
                referenced.update(action["evidenceIds"])
            unknown = sorted(referenced - known_evidence_ids)
            if unknown:
                return self._error_result(
                    "proposal cites unobserved evidence: "
                    + ", ".join(unknown),
                    rounds=rounds,
                    known_evidence_ids=known_evidence_ids,
                )

        if outcome == "propose":
            status = "completed"
        elif outcome == "abstain":
            status = "abstained"
        else:
            status = "needs_evidence"
        return self._result(
            ok=True,
            status=status,
            proposal=proposal,
            errors=[],
            rounds=rounds,
            known_evidence_ids=known_evidence_ids,
        )

    def run(
        self,
        objective: str,
        *,
        focus_issue_id: str | None = None,
    ) -> dict[str, Any]:
        messages = self._initial_messages(
            objective,
            focus_issue_id,
        )
        known_evidence_ids: set[str] = set()
        rounds = 0

        for round_index in range(self.max_tool_rounds):
            rounds += 1
            allow_tools = round_index < self.max_tool_rounds - 1
            if not allow_tools:
                allowed_evidence = ", ".join(
                    sorted(known_evidence_ids)
                ) or "(none)"
                messages.append({
                    "role": "user",
                    "content": (
                        FINALIZATION_PROMPT
                        + " Observed evidence IDs: "
                        + allowed_evidence
                        + ". Copy only these exact evidenceId values into "
                        + "diagnosis.evidenceIds and action.evidenceIds. "
                        + "Never use issueId, componentId, net name, file path, "
                        + "or a guessed ID as evidenceId. If none of these IDs "
                        + "support an action, use abstain or need_more_evidence."
                    ),
                })
            try:
                response = self._chat(messages, allow_tools=allow_tools)
                message = self._response_message(response)
            except Exception as error:
                return self._error_result(
                    str(error),
                    rounds=rounds,
                    known_evidence_ids=known_evidence_ids,
                )

            tool_calls = self._normalize_tool_calls(message)
            if tool_calls:
                if not allow_tools:
                    return self._error_result(
                        "maximum tool rounds exceeded",
                        rounds=rounds,
                        known_evidence_ids=known_evidence_ids,
                    )
                messages.append({
                    "role": "assistant",
                    "content": _extract_content_text(
                        message.get("content")
                    ),
                    "tool_calls": tool_calls,
                })

                for call in tool_calls:
                    function = call["function"]
                    name = str(function.get("name") or "")
                    argument_text = str(
                        function.get("arguments") or ""
                    ).strip()
                    if not argument_text:
                        parsed_arguments = {}
                    else:
                        try:
                            parsed_arguments = json.loads(
                                argument_text
                            )
                        except json.JSONDecodeError as error:
                            result = self.toolbox.record_rejection(
                                name,
                                "invalid tool arguments JSON: "
                                + str(error),
                            )
                            parsed_arguments = None
                        else:
                            if not isinstance(parsed_arguments, dict):
                                result = self.toolbox.record_rejection(
                                    name,
                                    "tool arguments must be a JSON object",
                                )
                                parsed_arguments = None
                            else:
                                result = None
                    if parsed_arguments is not None and "result" not in locals():
                        result = self.toolbox.execute(
                            name,
                            parsed_arguments,
                        )
                    elif parsed_arguments is not None:
                        result = self.toolbox.execute(
                            name,
                            parsed_arguments,
                        )
                    _collect_evidence_ids(
                        result,
                        known_evidence_ids,
                    )
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(
                            result,
                            ensure_ascii=False,
                        ),
                    })
                    if "result" in locals():
                        del result
                continue

            candidate = _extract_json_object(
                message.get("content")
            )
            if candidate is None:
                return self._error_result(
                    "model did not return a JSON object",
                    rounds=rounds,
                    known_evidence_ids=known_evidence_ids,
                )
            result = self._finalize_proposal(
                candidate,
                rounds=rounds,
                known_evidence_ids=known_evidence_ids,
            )
            result_errors = [
                str(item) for item in (result.get("errors") or [])
            ]
            if (
                not result.get("ok")
                and any(
                    "proposal cites unobserved evidence" in item
                    for item in result_errors
                )
            ):
                allowed_evidence = ", ".join(
                    sorted(known_evidence_ids)
                ) or "(none)"
                repair_messages = list(messages)
                repair_messages.append({
                    "role": "assistant",
                    "content": _extract_content_text(
                        message.get("content")
                    ),
                })
                repair_messages.append({
                    "role": "user",
                    "content": (
                        "Your previous proposal cited evidence IDs that were "
                        + "not observed during this run. Use only these exact "
                        + "observed evidence IDs: "
                        + allowed_evidence
                        + ". Return one corrected model-proposal-v1 JSON "
                        + "object. Do not call tools. If the observed evidence "
                        + "cannot support an action, set diagnosis.outcome to "
                        + "abstain or need_more_evidence."
                    ),
                })
                try:
                    repaired_response = self._chat(
                        repair_messages,
                        allow_tools=False,
                    )
                    repaired_message = self._response_message(
                        repaired_response
                    )
                    repaired_candidate = _extract_json_object(
                        repaired_message.get("content")
                    )
                except Exception:
                    repaired_candidate = None

                if repaired_candidate is not None:
                    repaired_result = self._finalize_proposal(
                        repaired_candidate,
                        rounds=rounds,
                        known_evidence_ids=known_evidence_ids,
                    )
                    repaired_errors = " ".join(
                        str(item)
                        for item in (repaired_result.get("errors") or [])
                    )
                    if (
                        repaired_result.get("ok")
                        or "proposal cites unobserved evidence"
                        not in repaired_errors
                    ):
                        return repaired_result
            return result

        return self._error_result(
            "maximum tool rounds exceeded",
            rounds=rounds,
            known_evidence_ids=known_evidence_ids,
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the read-only EDA Agent tool loop."
    )
    parser.add_argument("--detect-file", required=True)
    parser.add_argument("--models-file", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--request", default="Diagnose the detected issues and propose safe repair candidates.")
    parser.add_argument("--focus-issue-id", default="")
    parser.add_argument("--context-file", default="")
    parser.add_argument("--rules-file", default="")
    parser.add_argument("--history-dir", default="")
    parser.add_argument("--max-tool-rounds", type=int, default=6)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    detect = json.loads(
        Path(args.detect_file).read_text(encoding="utf-8")
    )
    context = (
        json.loads(Path(args.context_file).read_text(encoding="utf-8"))
        if args.context_file
        else {}
    )
    rules = (
        json.loads(Path(args.rules_file).read_text(encoding="utf-8"))
        if args.rules_file
        else None
    )
    toolbox = agent_tools.AgentToolbox(
        detect,
        context=context,
        history_dir=args.history_dir or None,
        rules=rules,
    )

    models = load_model_configs(args.models_file or None)
    model = select_model(models, args.model)
    orchestrator = AgentOrchestrator(
        toolbox,
        model,
        max_tool_rounds=args.max_tool_rounds,
    )

    if args.dry_run:
        messages = orchestrator._initial_messages(
            args.request,
            args.focus_issue_id or None,
        )
        print(json.dumps({
            "ok": True,
            "mode": "dry-run",
            "endpoint": orchestrator.endpoint,
            "model": model,
            "tools": orchestrator.tool_definitions,
            "messages": messages,
        }, ensure_ascii=False, indent=2))
        return 0

    result = orchestrator.run(
        args.request,
        focus_issue_id=args.focus_issue_id or None,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
