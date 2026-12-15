#!/usr/bin/env python3
"""Local-only web console for EDA Fixer.

The server intentionally shells out to the existing eda-fixer CLI. It does
not implement a second repair engine and it never edits project files.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import uuid


WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEB_DIR.parent
FIX_BIN = REPO_ROOT / "build" / "eda-fixer"
CONTEXT_BIN = REPO_ROOT / "build" / "context"
DETECT_BIN = REPO_ROOT / "build" / "detect"
PROPOSE_BIN = REPO_ROOT / "build" / "propose"
DECIDE_BIN = REPO_ROOT / "build" / "decide"
VISUAL_CAPTURE_BIN = REPO_ROOT / "build" / "visual_capture"
DETECT_ALL = REPO_ROOT / "scripts" / "detect_all.py"
AGENT_CONTEXT_SCRIPT = REPO_ROOT / "scripts" / "agent_context.py"
AGENT_PLAN_SCRIPT = REPO_ROOT / "scripts" / "agent_plan.py"
AGENT_REFLECTION_SCRIPT = (
    REPO_ROOT / "scripts" / "agent_reflection.py"
)


def normalize_project_path(value):
    text = str(value or "").strip()
    while (
        len(text) >= 2
        and text[0] == text[-1]
        and text[0] in {'"', "'"}
    ):
        text = text[1:-1].strip()
    return text


def parse_json_output(text: str):
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
            return value
        except json.JSONDecodeError:
            continue
    return None


def run_fix(arguments: list[str], runs_root: str, timeout: int = 180):
    if not FIX_BIN.exists():
        raise RuntimeError(f"eda-fixer binary not found: {FIX_BIN}")

    command = [
        str(FIX_BIN),
        "fix",
        *arguments,
        "--runs-root",
        runs_root,
    ]
    process = subprocess.Popen(
        command,
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            stdout, stderr = process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate()
        stderr += f"\nCommand timed out after {timeout}s"

    return {
        "ok": process.returncode == 0,
        "exitCode": process.returncode,
        "command": command,
        "stdout": stdout,
        "stderr": stderr,
        "data": parse_json_output(stdout),
    }


def run_binary(command: list[str], timeout: int = 300):
    process = subprocess.Popen(
        command,
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            stdout, stderr = process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate()
        stderr += f"\nCommand timed out after {timeout}s"
    return {
        "ok": process.returncode == 0,
        "exitCode": process.returncode,
        "command": command,
        "stdout": stdout,
        "stderr": stderr,
        "data": parse_json_output(stdout),
    }



EXECUTABLE_DECISION_ACTIONS = {
    "set_property",
    "connect_pin",
    "set_no_connect",
    "remove_dangling_wire",
    "rename_designator",
}


def validate_decision_selection(issue, decision, candidate_id):
    if not isinstance(issue, dict) or not isinstance(decision, dict):
        raise ValueError("issue and decision objects are required")
    if not candidate_id:
        raise ValueError("candidateId is required")
    if not DECIDE_BIN.exists():
        raise RuntimeError(f"decide binary not found: {DECIDE_BIN}")

    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix="-issue.json",
        encoding="utf-8",
        delete=False,
    ) as issue_handle:
        json.dump(issue, issue_handle, ensure_ascii=False)
        issue_path = Path(issue_handle.name)

    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix="-decision.json",
        encoding="utf-8",
        delete=False,
    ) as decision_handle:
        json.dump(decision, decision_handle, ensure_ascii=False)
        decision_path = Path(decision_handle.name)

    try:
        result = run_binary(
            [
                str(DECIDE_BIN),
                "--issue-file", str(issue_path),
                "--decision-file", str(decision_path),
                "--candidate-id", candidate_id,
            ],
            timeout=60,
        )
    finally:
        issue_path.unlink(missing_ok=True)
        decision_path.unlink(missing_ok=True)

    data = result.get("data")
    if (
        not result.get("ok")
        or not isinstance(data, dict)
        or not data.get("ok")
        or data.get("mode") != "selection"
    ):
        detail = result.get("stderr") or result.get("stdout") or result
        raise ValueError(f"candidate validation failed: {detail}")
    return data


def write_decision_record(runs_root, record):
    root = Path(runs_root)
    if not root.is_absolute():
        root = REPO_ROOT / root
    directory = root / "ai-decisions"
    directory.mkdir(parents=True, exist_ok=True)
    record_id = f"decision-{int(time.time())}-{uuid.uuid4().hex[:8]}"
    path = directory / f"{record_id}.json"
    path.write_text(
        json.dumps(record, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return record_id, path


def save_decide_suggestion(issue, decide_data, runs_root):
    decision = decide_data.get("decision")
    if not isinstance(decision, dict):
        return None
    record = {
        "recordId": None,
        "createdAtUnix": int(time.time()),
        "issue": {
            "code": issue.get("code", ""),
            "designator": issue.get("designator", ""),
            "fingerprint": issue.get("fingerprint", ""),
            "pcbName": issue.get("pcbName", ""),
        },
        "decision": decision,
        "selectedCandidateId": "",
        "selectedCandidate": None,
        "parameters": {},
        "confirmed": False,
        "status": "suggested",
        "executionPerformed": False,
        "model": decide_data.get("model", ""),
        "durationMs": decide_data.get("durationMs"),
        "context": decide_data.get("context", {}),
    }
    record_id, _ = write_decision_record(runs_root, record)
    return record_id


def resolve_runs_root(runs_root):
    root = Path(runs_root)
    if not root.is_absolute():
        root = REPO_ROOT / root
    return root.resolve()


def cleanup_detect_cache(cache_dir, keep=20):
    groups = {}
    for path in cache_dir.glob("*.json"):
        token = path.name.split(".", 1)[0]
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        item = groups.setdefault(token, {"mtime": 0.0, "paths": []})
        item["mtime"] = max(item["mtime"], mtime)
        item["paths"].append(path)
    ordered = sorted(
        groups.values(),
        key=lambda item: item["mtime"],
        reverse=True,
    )
    for item in ordered[keep:]:
        for path in item["paths"]:
            try:
                path.unlink()
            except OSError:
                pass


def cache_detect_context(
    detect_data,
    project,
    schematic,
    page,
    runs_root,
):
    root = resolve_runs_root(runs_root)
    cache_dir = root / ".detect-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    token = f"{int(time.time())}-{uuid.uuid4().hex[:8]}"

    cached_detect = {
        key: value
        for key, value in detect_data.items()
        if key != "planActions"
    }
    context_info = {
        "projectPath": project,
        "schematicName": schematic,
        "pageName": page,
        "available": detect_data.get("available", []),
    }
    (cache_dir / f"{token}.detect.json").write_text(
        json.dumps(cached_detect, ensure_ascii=False),
        encoding="utf-8",
    )
    (cache_dir / f"{token}.context.json").write_text(
        json.dumps(context_info, ensure_ascii=False),
        encoding="utf-8",
    )
    cleanup_detect_cache(cache_dir)
    return token


def build_agent_context_file(payload, issue_path, runs_root):
    if not AGENT_CONTEXT_SCRIPT.is_file():
        return None, {
            "used": False,
            "reason": "agent_context.py is missing",
        }

    root = resolve_runs_root(runs_root)
    command = [
        sys.executable,
        str(AGENT_CONTEXT_SCRIPT),
        "--issue-file",
        str(issue_path),
    ]
    source = ""
    run_id = str(payload.get("runId", "") or "").strip()
    token = str(payload.get("agentContextToken", "") or "").strip()

    if run_id and re.fullmatch(r"[A-Za-z0-9._-]+", run_id):
        run_dir = root / run_id
        if run_dir.is_dir():
            command.extend(["--run-dir", str(run_dir)])
            source = "run"

    if not source and token and re.fullmatch(
        r"[A-Za-z0-9._-]+", token
    ):
        cache_dir = root / ".detect-cache"
        detect_path = cache_dir / f"{token}.detect.json"
        context_path = cache_dir / f"{token}.context.json"
        if detect_path.is_file() and context_path.is_file():
            command.extend(
                [
                    "--detect-file",
                    str(detect_path),
                    "--context-file",
                    str(context_path),
                ]
            )
            source = "detect-only"

    if not source:
        return None, {
            "used": False,
            "reason": "no matching detection context",
        }

    command.extend(
        [
            "--history-dir",
            str(root / "ai-decisions"),
            "--max-related",
            "12",
            "--max-history",
            "5",
        ]
    )
    result = run_binary(command, timeout=60)
    context_data = result.get("data")
    if not result.get("ok") or not isinstance(context_data, dict):
        detail = (
            result.get("stderr")
            or result.get("stdout")
            or "context generation failed"
        )
        return None, {
            "used": False,
            "source": source,
            "error": str(detail)[:500],
        }

    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix="-agent-context.json",
        encoding="utf-8",
        delete=False,
    ) as handle:
        json.dump(context_data, handle, ensure_ascii=False)
        output_path = Path(handle.name)

    related = context_data.get("relatedIssues")
    history = context_data.get("similarHistory")
    return output_path, {
        "used": True,
        "source": source,
        "schemaVersion": context_data.get("schemaVersion", ""),
        "relatedIssueCount": (
            len(related) if isinstance(related, list) else 0
        ),
        "similarHistoryCount": (
            len(history) if isinstance(history, list) else 0
        ),
    }


def run_agent_plan(payload, runs_root):
    if not AGENT_PLAN_SCRIPT.is_file():
        raise RuntimeError("agent_plan.py is missing")

    root = resolve_runs_root(runs_root)
    command = [
        sys.executable,
        str(AGENT_PLAN_SCRIPT),
        "--decision-dir",
        str(root / "ai-decisions"),
    ]
    source = ""
    run_id = str(payload.get("runId", "") or "").strip()
    token = str(payload.get("agentContextToken", "") or "").strip()

    if run_id and re.fullmatch(r"[A-Za-z0-9._-]+", run_id):
        run_dir = root / run_id
        if run_dir.is_dir():
            command.extend(["--run-dir", str(run_dir)])
            source = "run"

    if not source and token and re.fullmatch(
        r"[A-Za-z0-9._-]+", token
    ):
        detect_path = (
            root / ".detect-cache" / f"{token}.detect.json"
        )
        if detect_path.is_file():
            command.extend(["--detect-file", str(detect_path)])
            source = "detect-only"

    if not source:
        raise ValueError(
            "no matching detection context for agent plan"
        )

    filter_path = None
    selectors = payload.get("issueSelectors")
    if isinstance(selectors, list) and selectors:
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix="-agent-plan-filter.json",
            encoding="utf-8",
            delete=False,
        ) as handle:
            json.dump(selectors, handle, ensure_ascii=False)
            filter_path = Path(handle.name)
        command.extend(["--filter-file", str(filter_path)])

    try:
        result = run_binary(command, timeout=60)
    finally:
        if filter_path is not None:
            filter_path.unlink(missing_ok=True)
    if isinstance(result.get("data"), dict):
        result["data"]["source"] = source
        result["data"]["filtered"] = filter_path is not None
    return result


def resolve_detect_artifact_for_payload(payload, runs_root):
    root = resolve_runs_root(runs_root)
    run_id = str(payload.get("runId", "") or "").strip()
    token = str(payload.get("agentContextToken", "") or "").strip()

    if run_id and re.fullmatch(r"[A-Za-z0-9._-]+", run_id):
        run_dir = root / run_id
        if run_dir.is_dir():
            candidates = []
            for path in run_dir.glob("round-*-detect.json"):
                middle = path.name.removeprefix("round-").split(
                    "-", 1
                )[0]
                if middle.isdigit():
                    candidates.append((int(middle), path))
            if candidates:
                return max(
                    candidates, key=lambda item: item[0]
                )[1]

    if token and re.fullmatch(r"[A-Za-z0-9._-]+", token):
        detect_path = (
            root / ".detect-cache" / f"{token}.detect.json"
        )
        if detect_path.is_file():
            return detect_path
    return None


def collect_missing_plan_issues(plan, detect):
    raw_issues = detect.get("issues")
    if not isinstance(raw_issues, list):
        raw_issues = []
    by_fingerprint = {}
    by_issue_id = {}
    for raw in raw_issues:
        if not isinstance(raw, dict):
            continue
        fingerprint = str(raw.get("fingerprint") or "")
        issue_id = str(raw.get("issueId") or "")
        if fingerprint:
            by_fingerprint[fingerprint] = raw
        if issue_id:
            by_issue_id[issue_id] = raw

    missing = []
    seen = set()
    for group in plan.get("groups", []):
        if not isinstance(group, dict):
            continue
        for issue in group.get("issues", []):
            if not isinstance(issue, dict) or not issue.get(
                "missingAiDecision"
            ):
                continue
            fingerprint = str(issue.get("fingerprint") or "")
            issue_id = str(issue.get("issueId") or "")
            raw = by_fingerprint.get(
                fingerprint
            ) or by_issue_id.get(issue_id)
            if raw is None:
                continue
            key = fingerprint or issue_id
            if key in seen:
                continue
            seen.add(key)
            missing.append((key, raw))
    return missing


def fill_missing_agent_decisions(payload, runs_root):
    plan_result = run_agent_plan(payload, runs_root)
    if not plan_result.get("ok") or not isinstance(
        plan_result.get("data"), dict
    ):
        return plan_result

    detect_path = resolve_detect_artifact_for_payload(
        payload, runs_root
    )
    if detect_path is None:
        raise ValueError("cannot resolve detection artifact for fill")
    detect = json.loads(
        detect_path.read_text(encoding="utf-8-sig")
    )
    if not isinstance(detect, dict):
        raise ValueError("detection artifact must be an object")

    missing = collect_missing_plan_issues(
        plan_result["data"], detect
    )
    try:
        max_fill = int(payload.get("maxFill", 3))
    except (TypeError, ValueError):
        max_fill = 3
    max_fill = max(1, min(5, max_fill))
    selected = missing[:max_fill]
    filled = []
    failed = []
    model_name = str(payload.get("model", "") or "").strip()

    for key, issue in selected:
        issue_path = None
        context_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix="-fill-issue.json",
                encoding="utf-8",
                delete=False,
            ) as handle:
                json.dump(issue, handle, ensure_ascii=False)
                issue_path = Path(handle.name)
            context_path, _ = build_agent_context_file(
                payload,
                issue_path,
                runs_root,
            )
            command = [
                str(DECIDE_BIN),
                "--issue-file",
                str(issue_path),
            ]
            if context_path is not None:
                command.extend(
                    ["--context-file", str(context_path)]
                )
            if model_name:
                command.extend(["--model", model_name])
            result = run_binary(command, timeout=180)
            data = result.get("data")
            if (
                not result.get("ok")
                or not isinstance(data, dict)
                or not isinstance(data.get("decision"), dict)
            ):
                detail = (
                    result.get("stderr")
                    or result.get("stdout")
                    or "decision generation failed"
                )
                failed.append(
                    {"key": key, "error": str(detail)[:500]}
                )
                continue
            record_id = save_decide_suggestion(
                issue, data, runs_root
            )
            filled.append(
                {
                    "key": key,
                    "recordId": record_id,
                    "model": data.get("model", ""),
                }
            )
        except Exception as error:
            failed.append({"key": key, "error": str(error)[:500]})
        finally:
            if issue_path is not None:
                issue_path.unlink(missing_ok=True)
            if context_path is not None:
                context_path.unlink(missing_ok=True)

    refreshed = run_agent_plan(payload, runs_root)
    refreshed_data = (
        refreshed.get("data")
        if isinstance(refreshed.get("data"), dict)
        else plan_result.get("data", {})
    )
    return {
        "ok": True,
        "data": refreshed_data,
        "attempted": len(selected),
        "filled": filled,
        "failed": failed,
        "remainingMissing": (
            refreshed_data.get("summary", {}).get(
                "missingAiDecision", 0
            )
        ),
    }


def resolve_agent_run_dir(run_id, runs_root):
    root = resolve_runs_root(runs_root)
    requested = str(run_id or "").strip()
    if requested and requested != "latest":
        if not re.fullmatch(r"[A-Za-z0-9._-]+", requested):
            raise ValueError("invalid run id")
        candidate = root / requested
        if candidate.is_dir():
            return candidate
        raise ValueError(f"run not found: {requested}")

    candidates = []
    for path in root.iterdir():
        if not path.is_dir() or not path.name[:1].isdigit():
            continue
        if not (path / "run-state.json").is_file():
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        candidates.append((mtime, path.name, path))
    if not candidates:
        raise ValueError("no run is available for reflection")
    return max(candidates, key=lambda item: item[0])[2]


def run_agent_reflection(payload, runs_root):
    if not AGENT_REFLECTION_SCRIPT.is_file():
        raise RuntimeError("agent_reflection.py is missing")
    run_dir = resolve_agent_run_dir(
        payload.get("runId", "latest"), runs_root
    )
    context_result = run_binary(
        [
            sys.executable,
            str(AGENT_REFLECTION_SCRIPT),
            "--run-dir",
            str(run_dir),
        ],
        timeout=60,
    )
    context_data = context_result.get("data")
    if not context_result.get("ok") or not isinstance(
        context_data, dict
    ):
        raise RuntimeError(
            "failed to build reflection context: "
            + str(
                context_result.get("stderr")
                or context_result.get("stdout")
                or ""
            )[:500]
        )

    context_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix="-agent-reflection.json",
            encoding="utf-8",
            delete=False,
        ) as handle:
            json.dump(context_data, handle, ensure_ascii=False)
            context_path = Path(handle.name)
        command = [
            str(DECIDE_BIN),
            "--reflection-file",
            str(context_path),
        ]
        model_name = str(payload.get("model", "") or "").strip()
        if model_name:
            command.extend(["--model", model_name])
        decide_result = run_binary(command, timeout=180)
    finally:
        if context_path is not None:
            context_path.unlink(missing_ok=True)

    return {
        "ok": bool(decide_result.get("ok")),
        "runId": run_dir.name,
        "exitCode": decide_result.get("exitCode"),
        "command": decide_result.get("command"),
        "stdout": decide_result.get("stdout", ""),
        "stderr": decide_result.get("stderr", ""),
        "data": decide_result.get("data"),
        "reflectionContext": context_data,
    }


def run_visual_review(payload, runs_root):
    project = normalize_project_path(payload.get("project", ""))
    issue = payload.get("issue")
    if not project:
        raise ValueError("project is required for visual review")
    if not isinstance(issue, dict):
        raise ValueError("issue object is required for visual review")
    if not VISUAL_CAPTURE_BIN.is_file():
        raise RuntimeError("visual_capture binary is missing")

    schematic = str(payload.get("schematic", "")).strip()
    page = str(payload.get("page", "")).strip()
    context_command = [
        str(CONTEXT_BIN),
        "--project",
        project,
    ]
    if schematic:
        context_command.extend(["--schematic", schematic])
    if page:
        context_command.extend(["--page", page])
    context_result = run_binary(context_command, timeout=180)
    context_data = context_result.get("data")
    if not context_result.get("ok") or not isinstance(
        context_data, dict
    ):
        detail = (
            context_result.get("stderr")
            or context_result.get("stdout")
            or "EDA context failed"
        )
        raise RuntimeError(
            "failed to read EDA context for visual capture: "
            + str(detail)[:500]
        )

    issue_path = None
    output_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix="-visual-issue.json",
            encoding="utf-8",
            delete=False,
        ) as handle:
            json.dump(issue, handle, ensure_ascii=False)
            issue_path = Path(handle.name)

        root = resolve_runs_root(
            str(payload.get("runsRoot", "runs"))
        )
        visual_dir = root / "ai-visual"
        visual_dir.mkdir(parents=True, exist_ok=True)
        output_path = (
            visual_dir
            / f"visual-{int(time.time())}-{uuid.uuid4().hex[:8]}.png"
        )
        capture_command = [
            str(VISUAL_CAPTURE_BIN),
            "--session",
            str(context_data.get("sessionId", "")),
            "--project-id",
            str(context_data.get("projectId", "")),
            "--schematic",
            str(context_data.get("schematicName", "")),
            "--page",
            str(context_data.get("pageName", "")),
            "--issue-file",
            str(issue_path),
            "--output",
            str(output_path),
        ]
        pcb_name = str(
            payload.get("pcbName")
            or issue.get("pcbName")
            or ""
        ).strip()
        if pcb_name:
            capture_command.extend(["--pcb-name", pcb_name])
        capture_result = run_binary(capture_command, timeout=120)
        if not capture_result.get("ok") or not output_path.is_file():
            detail = (
                capture_result.get("stderr")
                or capture_result.get("stdout")
                or "visual capture failed"
            )
            raise RuntimeError(str(detail)[:700])

        decide_command = [
            str(DECIDE_BIN),
            "--issue-file",
            str(issue_path),
            "--image-file",
            str(output_path),
            "--visual-review",
        ]
        model_name = str(payload.get("model", "") or "").strip()
        if model_name:
            decide_command.extend(["--model", model_name])
        decide_result = run_binary(decide_command, timeout=180)
        if not decide_result.get("ok") or not isinstance(
            decide_result.get("data"), dict
        ):
            detail = (
                decide_result.get("stderr")
                or decide_result.get("stdout")
                or "visual review failed"
            )
            raise RuntimeError(str(detail)[:700])

        image_bytes = output_path.read_bytes()
        data_url = (
            "data:image/png;base64,"
            + base64.b64encode(image_bytes).decode("ascii")
        )
        return {
            "ok": True,
            "imagePath": str(output_path),
            "imageDataUrl": data_url,
            "capture": capture_result.get("data", {}),
            "data": decide_result.get("data", {}),
        }
    finally:
        if issue_path is not None:
            issue_path.unlink(missing_ok=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "EDAFixerWeb/0.1"

    @property
    def runs_root(self) -> str:
        return self.server.runs_root  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):
        print(f"[web] {self.address_string()} {fmt % args}")

    def send_json(self, value, status=200):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_text(self, value: str, status=200, content_type="text/plain; charset=utf-8"):
        body = value.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid JSON: {error}") from error

    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        runs_root = query.get("runsRoot", [self.runs_root])[0]

        try:
            if parsed.path == "/":
                self.send_text(
                    (WEB_DIR / "index.html").read_text(encoding="utf-8"),
                    content_type="text/html; charset=utf-8",
                )
                return

            if parsed.path == "/api/health":
                self.send_json({"ok": True, "repoRoot": str(REPO_ROOT)})
                return

            if parsed.path == "/api/status":
                args = ["--status"]
                run_id = query.get("runId", [""])[0]
                if run_id:
                    args.extend(["--run-id", run_id])
                self.send_json(run_fix(args, runs_root))
                return

            if parsed.path == "/api/history":
                limit = query.get("limit", ["10"])[0]
                self.send_json(
                    run_fix(
                        ["--history", "--limit", limit],
                        runs_root,
                    )
                )
                return

            if parsed.path == "/api/report":
                run_id = query.get("runId", ["latest"])[0]
                output_format = query.get("format", ["markdown"])[0]
                args = ["--report", run_id]
                if output_format in {"markdown", "json"}:
                    args.extend(["--report-format", output_format])
                result = run_fix(args, runs_root)
                if output_format == "markdown":
                    result["text"] = result["stdout"]
                self.send_json(result)
                return

            if parsed.path == "/api/diff":
                run_id = query.get("runId", ["latest"])[0]
                self.send_json(
                    run_fix(["--diff", run_id], runs_root)
                )
                return

            if parsed.path == "/api/metrics":
                limit = query.get("limit", ["20"])[0]
                output_format = query.get("format", ["markdown"])[0]
                args = ["--metrics", "--limit", limit]
                if output_format in {"markdown", "json"}:
                    args.extend(["--metrics-format", output_format])
                result = run_fix(args, runs_root)
                if output_format == "markdown":
                    result["text"] = result["stdout"]
                self.send_json(result)
                return

            self.send_json({"ok": False, "error": "Not found"}, 404)
        except Exception as error:
            self.send_json({"ok": False, "error": str(error)}, 500)

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            payload = self.read_json()

            if parsed.path == "/api/models":
                self.send_json(
                    run_binary([str(PROPOSE_BIN), "--list-models"], timeout=30)
                )
                return

            if parsed.path == "/api/model-compare":
                project = normalize_project_path(payload.get("project", ""))
                designator = str(payload.get("designator", "")).strip()
                request = str(payload.get("request", "")).strip()
                if not project or not designator or not request:
                    raise ValueError(
                        "project, designator, and request are required"
                    )

                context_args = [str(CONTEXT_BIN), "--project", project]
                schematic = str(payload.get("schematic", "")).strip()
                page = str(payload.get("page", "")).strip()
                if schematic:
                    context_args.extend(["--schematic", schematic])
                if page:
                    context_args.extend(["--page", page])

                context_result = run_binary(context_args, timeout=180)
                context_data = context_result.get("data")
                if (
                    not context_result.get("ok")
                    or not isinstance(context_data, dict)
                    or not context_data.get("ok")
                ):
                    self.send_json(context_result, 400)
                    return

                command = [
                    str(PROPOSE_BIN),
                    "--session", str(context_data.get("sessionId", "")),
                    "--project-id", str(context_data.get("projectId", "")),
                    "--schematic", str(context_data.get("schematicName", "")),
                    "--page", str(context_data.get("pageName", "")),
                    "--designator", designator,
                    "--request", request,
                    "--compare-all",
                ]
                self.send_json(run_binary(command, timeout=600))
                return

            if parsed.path == "/api/decide":
                issue = payload.get("issue")
                if not isinstance(issue, dict):
                    raise ValueError("issue object is required")
                if not issubclass(type(issue.get("code")), str) or not issue.get("code"):
                    raise ValueError("issue.code is required")
                request_text = str(payload.get("request", "")).strip()
                model_name = str(payload.get("model", "")).strip()
                runs_root = str(
                    payload.get("runsRoot", self.runs_root)
                )
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    suffix=".json",
                    encoding="utf-8",
                    delete=False,
                ) as handle:
                    json.dump(issue, handle, ensure_ascii=False)
                    issue_path = Path(handle.name)

                context_path = None
                context_meta = {"used": False}
                try:
                    context_path, context_meta = (
                        build_agent_context_file(
                            payload,
                            issue_path,
                            runs_root,
                        )
                    )
                    command = [
                        str(DECIDE_BIN),
                        "--issue-file",
                        str(issue_path),
                    ]
                    if context_path is not None:
                        command.extend(
                            ["--context-file", str(context_path)]
                        )
                    if request_text:
                        command.extend(["--request", request_text])
                    if model_name:
                        command.extend(["--model", model_name])
                    result = run_binary(command, timeout=180)
                finally:
                    issue_path.unlink(missing_ok=True)
                    if context_path is not None:
                        context_path.unlink(missing_ok=True)

                if isinstance(result.get("data"), dict):
                    result["data"]["agentContextBuild"] = context_meta
                    if result.get("ok") and isinstance(
                        result["data"].get("decision"), dict
                    ):
                        record_id = save_decide_suggestion(
                            issue,
                            result["data"],
                            runs_root,
                        )
                        if record_id:
                            result["data"]["decisionRecordId"] = record_id

                self.send_json(result)
                return

            if parsed.path == "/api/agent-plan":
                runs_root = str(
                    payload.get("runsRoot", self.runs_root)
                )
                self.send_json(
                    run_agent_plan(payload, runs_root)
                )
                return

            if parsed.path == "/api/agent-plan-fill":
                runs_root = str(
                    payload.get("runsRoot", self.runs_root)
                )
                self.send_json(
                    fill_missing_agent_decisions(
                        payload, runs_root
                    )
                )
                return

            if parsed.path == "/api/agent-reflection":
                runs_root = str(
                    payload.get("runsRoot", self.runs_root)
                )
                self.send_json(
                    run_agent_reflection(payload, runs_root)
                )
                return

            if parsed.path == "/api/visual-review":
                runs_root = str(
                    payload.get("runsRoot", self.runs_root)
                )
                self.send_json(
                    run_visual_review(payload, runs_root)
                )
                return

            if parsed.path == "/api/detect":
                project = normalize_project_path(payload.get("project", ""))
                if not project:
                    raise ValueError("Project path is required")

                detect_args = [
                    sys.executable,
                    str(DETECT_ALL),
                    "--project",
                    project,
                ]
                schematic = str(payload.get("schematic", "")).strip()
                page = str(payload.get("page", "")).strip()
                if schematic:
                    detect_args.extend(["--schematic", schematic])
                if page:
                    detect_args.extend(["--page", page])
                if bool(payload.get("skipDrc", False)):
                    detect_args.append("--skip-drc")

                detect_result = run_binary(detect_args, timeout=600)
                detect_data = detect_result.get("data")
                if not isinstance(detect_data, dict):
                    self.send_json(detect_result, 400)
                    return

                status_map = {
                    "auto": "ready_for_auto",
                    "confirm": "awaiting_approval",
                    "suggest": "suggestion_only",
                    "refuse": "blocked",
                }
                actions = []
                for index, issue in enumerate(detect_data.get("issues", []), 1):
                    action = dict(issue)
                    policy = issue.get("policy", {})
                    level = str(policy.get("level", "refuse"))
                    action["issueId"] = f"检测-{index}"
                    action["riskLevel"] = level
                    action["status"] = status_map.get(level, "blocked")
                    action["allowedActions"] = []
                    action["requiresHumanApproval"] = True
                    action["autoRepairable"] = False
                    action["selectedAction"] = None
                    actions.append(action)

                detect_data["planActions"] = actions
                detect_data["detectOnly"] = True
                try:
                    detect_data["agentContextToken"] = (
                        cache_detect_context(
                            detect_data,
                            project,
                            schematic,
                            page,
                            str(payload.get(
                                "runsRoot", self.runs_root
                            )),
                        )
                    )
                except OSError as error:
                    detect_data["agentContextError"] = str(error)
                detect_result["data"] = detect_data
                detect_result["ok"] = bool(detect_data.get("ok"))
                self.send_json(detect_result)
                return

            if parsed.path == "/api/decision-confirm":
                issue = payload.get("issue")
                decision = payload.get("decision")
                candidate_id = str(
                    payload.get("candidateId", "")
                ).strip()
                confirmed = bool(payload.get("confirmed", False))
                parameters = payload.get("parameters") or {}
                if not isinstance(parameters, dict):
                    raise ValueError("parameters must be an object")

                validated = validate_decision_selection(
                    issue, decision, candidate_id
                )
                candidate = validated.get("selectedCandidate") or {}
                action = str(candidate.get("action", "")).strip()
                if not action:
                    raise ValueError("selected candidate has no action")

                runs_root = str(
                    payload.get("runsRoot", self.runs_root)
                )
                record = {
                    "recordId": None,
                    "createdAtUnix": int(time.time()),
                    "issue": {
                        "code": issue.get("code", ""),
                        "designator": issue.get("designator", ""),
                        "fingerprint": issue.get("fingerprint", ""),
                        "pcbName": issue.get("pcbName", ""),
                    },
                    "decision": validated.get("decision", decision),
                    "selectedCandidateId": candidate_id,
                    "selectedCandidate": candidate,
                    "parameters": parameters,
                    "confirmed": confirmed,
                    "status": "recorded_only",
                    "executionPerformed": False,
                }

                if action not in EXECUTABLE_DECISION_ACTIONS:
                    record["status"] = "recorded_only"
                    record_id, record_path = write_decision_record(
                        runs_root, record
                    )
                    record["recordId"] = record_id
                    record_path.write_text(
                        json.dumps(record, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    self.send_json({
                        "ok": True,
                        "status": "recorded_only",
                        "executionPerformed": False,
                        "recordId": record_id,
                        "recordPath": str(record_path),
                        "selectedCandidate": candidate,
                    })
                    return

                if not confirmed:
                    record["status"] = "awaiting_approval"
                    record_id, record_path = write_decision_record(
                        runs_root, record
                    )
                    record["recordId"] = record_id
                    record_path.write_text(
                        json.dumps(record, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    self.send_json({
                        "ok": True,
                        "status": "awaiting_approval",
                        "executionPerformed": False,
                        "recordId": record_id,
                        "recordPath": str(record_path),
                    })
                    return

                project = normalize_project_path(payload.get("project", ""))
                if not project:
                    raise ValueError(
                        "project is required to execute selected candidate"
                    )

                project_path = Path(project)
                try:
                    if project_path.is_file():
                        mode = project_path.stat().st_mode
                        if not (mode & 0o200):
                            raise ValueError(
                                "工程文件是只读的。请在嘉立创 EDA 中另存为"
                                "可写工作副本，并关闭原工程后重试。"
                            )
                    elif project_path.is_dir() and not os.access(project_path, os.W_OK):
                        raise ValueError(
                            "工程目录不可写。请使用可写工作副本。"
                        )
                except OSError as error:
                    raise ValueError(f"无法检查工程写权限：{error}") from error

                value = str(parameters.get("value", "")).strip()
                target_net = str(
                    parameters.get("targetNet", "")
                ).strip()
                property_name = str(
                    parameters.get("property", "Value")
                ).strip() or "Value"

                if action == "set_property" and not value:
                    raise ValueError(
                        "set_property requires parameters.value"
                    )
                if action == "connect_pin" and not target_net:
                    raise ValueError(
                        "connect_pin requires parameters.targetNet"
                    )

                plan_args = ["--project", project]
                schematic = str(payload.get("schematic", "")).strip()
                page = str(payload.get("page", "")).strip()
                if schematic:
                    plan_args.extend(["--schematic", schematic])
                if page:
                    plan_args.extend(["--page", page])

                plan_result = run_fix(plan_args, runs_root, timeout=600)
                plan_data = plan_result.get("data")
                if (
                    not plan_result.get("ok")
                    or not isinstance(plan_data, dict)
                    or not plan_data.get("ok")
                    or not plan_data.get("runId")
                ):
                    record["status"] = "plan_failed"
                    record_id, _ = write_decision_record(runs_root, record)
                    self.send_json({
                        "ok": True,
                        "status": "plan_failed",
                        "executionPerformed": False,
                        "executionOk": False,
                        "recordId": record_id,
                        "planResult": plan_result,
                    })
                    return

                run_id = str(plan_data["runId"])
                execution_args = [
                    "--resume", run_id,
                    "--apply",
                ]
                fingerprint = str(
                    issue.get("fingerprint", "")
                ).strip()
                code = str(issue.get("code", "")).strip()
                if fingerprint:
                    execution_args.extend([
                        "--select-fingerprint",
                        f"{fingerprint}={action}",
                    ])
                elif code:
                    execution_args.extend([
                        "--select-code",
                        f"{code}={action}",
                    ])
                else:
                    raise ValueError(
                        "selected candidate requires an issue selector"
                    )

                if action == "set_property":
                    execution_args.extend([
                        "--property", property_name,
                        "--value", value,
                    ])
                elif action == "connect_pin":
                    execution_args.extend(["--target-net", target_net])

                record["status"] = "execution_started"
                record["runId"] = run_id
                record["action"] = action
                record_id, record_path = write_decision_record(
                    runs_root, record
                )
                record["recordId"] = record_id

                execution_result = run_fix(
                    execution_args, runs_root, timeout=900
                )
                execution_ok = bool(execution_result.get("ok"))
                status = (
                    "applied_and_verified"
                    if execution_ok else
                    "execution_failed_or_rolled_back"
                )

                execution_summary = {}
                if not execution_ok:
                    run_directory = Path(
                        plan_data.get("runDirectory", "")
                    )
                    rollback_path = run_directory / "rollback.json"
                    if rollback_path.is_file():
                        try:
                            rollback = json.loads(
                                rollback_path.read_text(encoding="utf-8")
                            )
                            failure = rollback.get("failure") or {}
                            failure_result = failure.get("result") or {}
                            netlist = failure_result.get(
                                "netlistVerification"
                            ) or {}
                            execution_summary = {
                                "rolledBack":
                                    rollback.get("status") == "rolled_back",
                                "recoveryVerified": bool(
                                    rollback.get("recoveryVerified")
                                ),
                                "snapshotRestored": bool(
                                    (rollback.get("compare") or {}).get(
                                        "identical"
                                    )
                                ),
                                "failureStage":
                                    failure.get("stage", ""),
                                "netlistVerification": netlist,
                            }
                        except (OSError, json.JSONDecodeError):
                            execution_summary = {}

                record["status"] = status
                record["executionPerformed"] = True
                record["executionOk"] = execution_ok
                record["executionSummary"] = execution_summary
                record_path.write_text(
                    json.dumps(record, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

                self.send_json({
                    "ok": True,
                    "status": status,
                    "executionPerformed": True,
                    "executionOk": execution_ok,
                    "executionSummary": execution_summary,
                    "recordId": record_id,
                    "recordPath": str(record_path),
                    "runId": run_id,
                    "planResult": plan_result,
                    "executionResult": execution_result,
                })
                return

            if parsed.path == "/api/plan":
                project = normalize_project_path(payload.get("project", ""))
                if not project:
                    raise ValueError("Project path is required")
                args = ["--project", project]
                schematic = str(payload.get("schematic", "")).strip()
                page = str(payload.get("page", "")).strip()
                if schematic:
                    args.extend(["--schematic", schematic])
                if page:
                    args.extend(["--page", page])
                runs_root = str(payload.get("runsRoot", self.runs_root))
                result = run_fix(args, runs_root)
                data = result.get("data")
                if isinstance(data, dict) and data.get("runDirectory"):
                    run_dir = Path(data["runDirectory"])
                    state_path = run_dir / "run-state.json"
                    if state_path.exists():
                        state = json.loads(state_path.read_text(encoding="utf-8"))
                        plan_name = state.get("planArtifact", "round-1-plan.json")
                        plan_path = run_dir / plan_name
                        if plan_path.exists():
                            plan = json.loads(plan_path.read_text(encoding="utf-8"))
                            data["planActions"] = plan.get("actions", [])
                            data["netImpacts"] = plan.get("netImpacts", {})
                detect_name = state.get(
                    "detectArtifact", "round-1-detect.json"
                )
                detect_path = run_dir / detect_name
                if detect_path.exists():
                    detect = json.loads(
                        detect_path.read_text(encoding="utf-8")
                    )
                    data["designReport"] = detect.get("design", {})
                    data["pcbReport"] = detect.get("pcb", {})
                    data["ignoredDiagnostics"] = detect.get(
                        "ignoredDiagnostics", []
                    )
                self.send_json(result)
                return

            if parsed.path == "/api/execute":
                run_id = str(payload.get("runId", "")).strip()
                selection = payload.get("selection") or {}
                code = str(selection.get("code", "")).strip()
                fingerprint = str(selection.get("fingerprint", "")).strip()
                action = str(selection.get("action", "")).strip()
                if not run_id or not action or (not code and not fingerprint):
                    raise ValueError("runId, issue selector, and action are required")

                args = ["--resume", run_id, "--apply"]
                if fingerprint:
                    args.extend([
                        "--select-fingerprint",
                        f"{fingerprint}={action}",
                    ])
                else:
                    args.extend(["--select-code", f"{code}={action}"])
                target_net = str(selection.get("targetNet", "")).strip()
                property_name = str(selection.get("property", "")).strip()
                value = str(selection.get("value", "")).strip()
                if action == "connect_pin":
                    if not target_net:
                        raise ValueError("connect_pin requires a target net")
                    args.extend(["--target-net", target_net])
                if action == "set_property":
                    if not property_name or not value:
                        raise ValueError("set_property requires a property and value")
                    args.extend(["--property", property_name, "--value", value])

                runs_root = str(payload.get("runsRoot", self.runs_root))
                self.send_json(run_fix(args, runs_root))
                return

            if parsed.path == "/api/rollback":
                run_id = str(payload.get("runId", "latest")).strip() or "latest"
                runs_root = str(payload.get("runsRoot", self.runs_root))
                self.send_json(
                    run_fix(["--rollback", run_id], runs_root)
                )
                return

            self.send_json({"ok": False, "error": "Not found"}, 404)
        except Exception as error:
            self.send_json({"ok": False, "error": str(error)}, 400)


def main():
    parser = argparse.ArgumentParser(description="Local EDA Fixer web console")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--runs-root",
        default=os.environ.get("EDA_RUNS_ROOT", str(REPO_ROOT / "runs")),
    )
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.runs_root = args.runs_root  # type: ignore[attr-defined]
    print(f"EDA Fixer web console: http://{args.host}:{args.port}")
    print(f"Repository: {REPO_ROOT}")
    print(f"Runs root: {args.runs_root}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
