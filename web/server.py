#!/usr/bin/env python3
"""Local-only web console for EDA Fixer.

The server intentionally shells out to the existing eda-fixer CLI. It does
not implement a second repair engine and it never edits project files.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
from http.cookies import SimpleCookie
import html as html_lib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse
import uuid
import webbrowser


WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEB_DIR.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
if str(WEB_DIR) not in sys.path:
    sys.path.insert(0, str(WEB_DIR))
from studio_drop import (
    normalize_project_path,
    normalize_studio_drop_name,
    resolve_studio_drop_project,
)
from detect_all import (
    close_headless_session,
    open_headless_session,
    prepare_windows_project_copy,
    project_needs_windows_copy,
    resolve_headless_project_path,
)
from eprj3_mutation_runner import discover_eda_cli
from local_env import load_local_env
from update_manager import StudioUpdateManager
from app_update import release_page_url
from update_installer import launch_staged_update
from project_lock import ProjectLock, ProjectLockTimeout, default_lock_root
from job_store import JobStore
from process_control import (
    popen_group_kwargs,
    restrict_file_to_current_user,
    terminate_process_tree,
)

PROJECT_LOCK_ROOT = default_lock_root()
JOB_WORKER_SCRIPT = REPO_ROOT / "scripts" / "job_worker.py"
AGENT_ORCHESTRATOR_SCRIPT = (
    REPO_ROOT / "scripts" / "agent_orchestrator.py"
)
BINARY_SUFFIX = ".exe" if os.name == "nt" else ""

UPDATE_MANAGER = StudioUpdateManager(REPO_ROOT)


def resolve_binary_path(name: str) -> Path:
    filename = name + BINARY_SUFFIX
    candidates: list[Path] = []

    override_dir = os.environ.get("EDA_FIXER_BIN_DIR", "").strip()
    if override_dir:
        candidates.append(Path(override_dir) / filename)

    if getattr(sys, "frozen", False):
        frozen_base = Path(
            getattr(sys, "_MEIPASS", Path(sys.executable).parent)
        )
        candidates.extend(
            [
                Path(sys.executable).parent / "bin" / filename,
                frozen_base / "bin" / filename,
                frozen_base / filename,
            ]
        )

    if os.name == "nt":
        candidates.extend(
            [
                REPO_ROOT / "build-windows" / "Release" / filename,
                REPO_ROOT / "build-windows" / filename,
                REPO_ROOT / "build" / "Release" / filename,
                REPO_ROOT / "build" / filename,
                REPO_ROOT / "bin" / filename,
            ]
        )
    else:
        candidates.extend(
            [
                REPO_ROOT / "build" / filename,
                REPO_ROOT / "bin" / filename,
            ]
        )

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0] if candidates else REPO_ROOT / "build" / filename


FIX_BIN = resolve_binary_path("eda-fixer")
CONTEXT_BIN = resolve_binary_path("context")
DETECT_BIN = resolve_binary_path("detect")
PROPOSE_BIN = resolve_binary_path("propose")
DECIDE_BIN = resolve_binary_path("decide")
VISUAL_CAPTURE_BIN = resolve_binary_path("visual_capture")
DETECT_ALL = REPO_ROOT / "scripts" / "detect_all.py"
STUDIO_EVIDENCE_MODES = (
    ("projected", "跨层投影检查"),
    ("same-layer", "同层间距检查"),
)
STUDIO_EVIDENCE_MODE_LABELS = dict(STUDIO_EVIDENCE_MODES)
MAX_STUDIO_EVIDENCE_BYTES = 5 * 1024 * 1024
AGENT_CONTEXT_SCRIPT = REPO_ROOT / "scripts" / "agent_context.py"
AGENT_PLAN_SCRIPT = REPO_ROOT / "scripts" / "agent_plan.py"
AGENT_REFLECTION_SCRIPT = (
    REPO_ROOT / "scripts" / "agent_reflection.py"
)
MAX_JSON_BODY_BYTES = 2 * 1024 * 1024
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
DEFAULT_SUBPROCESS_TIMEOUT_SECONDS = 900
DEFAULT_CANCEL_GRACE_SECONDS = 300


READ_ONLY_LOCK_PATHS = frozenset({
    "/api/detect",
    "/api/detect/jobs",
    "/api/model-compare",
    "/api/visual-review",
    "/api/studio-evidence",
    "/api/studio-evidence/capture",
    "/api/agent-run",
    "/api/studio-agent-context",
    "/api/agent-context",
    "/api/agent-plan",
    "/api/agent-plan-fill",
    "/api/agent-reflection",
})


def project_lock_mode(path):
    return "shared" if path in READ_ONLY_LOCK_PATHS else "exclusive"


RUN_PROJECT_KEYS = frozenset({
    "project",
    "projectpath",
    "project_path",
    "sourceproject",
    "source_project",
    "targetproject",
    "target_project",
})
SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9._-]+$")


def looks_like_project_path(value):
    text = str(value or "").strip()
    if not text or "://" in text:
        return False
    lower = text.lower()
    return (
        lower.endswith((".eprj3", ".epro2"))
        or "/" in text
        or "\\" in text
    )


def find_project_path(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if (
                str(key).lower() in RUN_PROJECT_KEYS
                and isinstance(item, str)
                and looks_like_project_path(item)
            ):
                return normalize_project_path(item)
        for item in value.values():
            found = find_project_path(item)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = find_project_path(item)
            if found:
                return found
    return ""


def resolve_run_project(runs_root, run_id):
    run_id = str(run_id or "").strip()
    if (
        not run_id
        or ".." in run_id
        or not SAFE_RUN_ID.match(run_id)
    ):
        return ""
    try:
        root = resolve_runs_root(runs_root)
    except Exception:
        return ""
    run_dir = (root / run_id).resolve()
    if run_dir.parent != root or not run_dir.is_dir():
        return ""
    candidates = [
        run_dir / "state.json",
        run_dir / "plan.json",
        run_dir / "run.json",
    ]
    seen = set()
    for candidate in list(candidates) + list(run_dir.glob("*.json")):
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            if (
                not candidate.is_file()
                or candidate.stat().st_size > 4 * 1024 * 1024
            ):
                continue
            payload = json.loads(
                candidate.read_text(encoding="utf-8")
            )
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        found = find_project_path(payload)
        if found:
            return found
    return ""


def acquire_project_lock(
    path,
    payload,
    lock_root=None,
    runs_root=None,
):
    if not isinstance(payload, dict):
        return None
    project = normalize_project_path(payload.get("project", ""))
    if not project:
        run_id = str(
            payload.get("runId")
            or payload.get("run_id")
            or ""
        ).strip()
        if (
            run_id
            and runs_root
            and ".." not in run_id
            and SAFE_RUN_ID.match(run_id)
        ):
            project = resolve_run_project(runs_root, run_id)
            if not project:
                effective_root = Path(
                    lock_root
                    if lock_root is not None
                    else PROJECT_LOCK_ROOT
                ).expanduser().resolve()
                project = str(
                    effective_root / "_run_scopes" / run_id
                )
        if not project:
            return None
    lock = ProjectLock(
        project,
        lock_root if lock_root is not None else PROJECT_LOCK_ROOT,
        mode=project_lock_mode(path),
        owner=f"web:{os.getpid()}",
        timeout=0.0,
    )
    return lock.acquire()


def is_loopback_host(value):
    host = str(value or "").strip().lower().strip("[]")
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def request_hostname(host_header):
    raw = str(host_header or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse("//" + raw)
    except ValueError:
        return ""
    return str(parsed.hostname or "").strip("[]").lower()


def allowed_hosts_for(host, extra_hosts=()):
    allowed = set(LOOPBACK_HOSTS)
    for value in extra_hosts:
        normalized = str(value or "").strip().lower().strip("[]")
        if normalized:
            allowed.add(normalized)
    normalized_host = str(host or "").strip().lower().strip("[]")
    if normalized_host and normalized_host not in {"0.0.0.0", "::"}:
        allowed.add(normalized_host)
    return allowed


def configure_server(
    server,
    *,
    host,
    runs_root,
    auth_token="",
    allowed_hosts=(),
):
    server.runs_root = str(resolve_runs_root(runs_root))
    server.auth_token = str(auth_token or "")
    server.allow_network = not is_loopback_host(host)
    server.allowed_hosts = allowed_hosts_for(host, allowed_hosts)
    server.csrf_token = secrets.token_urlsafe(32)
    server.operation_lock = threading.Lock()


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


def configured_seconds(
    env_name: str,
    fallback: int,
    *,
    minimum: int = 1,
    maximum: int = 86400,
) -> int:
    raw = str(os.environ.get(env_name, "")).strip()
    if not raw:
        return fallback
    try:
        value = int(raw)
    except ValueError:
        return fallback
    if value < minimum or value > maximum:
        return fallback
    return value


def subprocess_timeout_seconds() -> int:
    return configured_seconds(
        "EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS",
        DEFAULT_SUBPROCESS_TIMEOUT_SECONDS,
    )


def web_command_timeout_seconds() -> int:
    return configured_seconds(
        "EDA_FIXER_WEB_COMMAND_TIMEOUT_SECONDS",
        subprocess_timeout_seconds() + 120,
        minimum=30,
    )


def web_cancel_grace_seconds() -> int:
    return configured_seconds(
        "EDA_FIXER_CANCEL_GRACE_SECONDS",
        DEFAULT_CANCEL_GRACE_SECONDS,
        minimum=10,
        maximum=3600,
    )


def stop_process_group(process, grace_seconds: int):
    terminate_process_tree(
        process,
        grace_seconds=grace_seconds,
    )
    return process.communicate()


def run_fix(
    arguments: list[str],
    runs_root: str,
    timeout: int | None = None,
):
    if not FIX_BIN.exists():
        raise RuntimeError(f"eda-fixer binary not found: {FIX_BIN}")
    if timeout is None or timeout <= 0:
        timeout = web_command_timeout_seconds()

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
        **popen_group_kwargs(hide_window=True),
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        grace = web_cancel_grace_seconds()
        stdout, stderr = stop_process_group(process, grace)
        stderr += (
            f"\nCommand timed out after {timeout}s; "
            f"rollback grace was {grace}s"
        )

    return {
        "ok": process.returncode == 0,
        "exitCode": process.returncode,
        "command": command,
        "stdout": stdout,
        "stderr": stderr,
        "data": parse_json_output(stdout),
    }


def run_binary(command: list[str], timeout: int = 300, env=None):
    process = subprocess.Popen(
        command,
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **popen_group_kwargs(hide_window=True),
        env=env,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        stdout, stderr = stop_process_group(process, 10)
        stderr += f"\nCommand timed out after {timeout}s"
    return {
        "ok": process.returncode == 0,
        "exitCode": process.returncode,
        "command": command,
        "stdout": stdout,
        "stderr": stderr,
        "data": parse_json_output(stdout),
    }



def acquire_managed_headless_project(project):
    cli_path = discover_eda_cli("")
    source = resolve_headless_project_path(project)
    execution_project = source
    temporary_root = ""
    session_id = ""
    try:
        if project_needs_windows_copy(source):
            execution_project, temporary_root = (
                prepare_windows_project_copy(source)
            )
        session_id = open_headless_session(
            cli_path,
            execution_project,
        )
    except Exception:
        if temporary_root:
            shutil.rmtree(temporary_root, ignore_errors=True)
        raise
    env = os.environ.copy()
    env["EDA_CLI"] = cli_path
    env["EDA_FIXER_SESSION_ID"] = session_id
    return {
        "project": execution_project,
        "temporaryRoot": temporary_root,
        "cliPath": cli_path,
        "sessionId": session_id,
        "env": env,
    }


def release_managed_headless_project(session):
    if not isinstance(session, dict):
        return
    session_id = str(session.get("sessionId") or "")
    cli_path = str(session.get("cliPath") or "")
    temporary_root = str(session.get("temporaryRoot") or "")
    if session_id and cli_path:
        try:
            close_headless_session(cli_path, session_id)
        except Exception as error:
            print(
                "[studio] failed to close headless session: "
                + str(error),
                file=sys.stderr,
            )
    if temporary_root:
        try:
            shutil.rmtree(temporary_root)
        except Exception as error:
            print(
                "[studio] failed to remove temporary project: "
                + str(error),
                file=sys.stderr,
            )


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
            "pcbUuid": issue.get("pcbUuid", ""),
            "pcbScope": issue.get("pcbScope", ""),
            "baseFingerprint": issue.get("baseFingerprint", ""),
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


def cache_studio_job_context(payload, runs_root):
    job_id = str(payload.get("jobId", "") or "").strip()
    if not job_id or not re.fullmatch(r"[A-Za-z0-9._-]+", job_id):
        raise ValueError("valid detection jobId is required")

    jobs_root = jobs_root_for(runs_root)
    store = JobStore(jobs_root)
    job = store.get(job_id)
    if job is None:
        raise ValueError("detection job not found")
    if str(job.get("kind") or "") != "detect":
        raise ValueError("job is not a detection job")
    if str(job.get("status") or "") != "succeeded":
        raise ValueError("detection job has not succeeded")

    detection = job.get("result")
    if not isinstance(detection, dict):
        raise ValueError("detection job has no result object")

    job_payload = (
        job.get("payload")
        if isinstance(job.get("payload"), dict)
        else {}
    )
    project = normalize_project_path(
        job_payload.get("project", "")
    )
    token = cache_detect_context(
        detection,
        project,
        str(job_payload.get("schematic", "")).strip(),
        str(job_payload.get("page", "")).strip(),
        runs_root,
    )
    return {
        "ok": True,
        "jobId": job_id,
        "agentContextToken": token,
    }


def run_studio_agent(payload, runs_root):
    job_id = str(payload.get("jobId", "") or "").strip()
    if not job_id or not re.fullmatch(r"[A-Za-z0-9.\_-]+", job_id):
        raise ValueError("valid detection jobId is required")

    store = JobStore(jobs_root_for(runs_root))
    job = store.get(job_id)
    if job is None:
        raise ValueError("detection job not found")
    if str(job.get("kind") or "") != "detect":
        raise ValueError("job is not a detection job")
    if str(job.get("status") or "") != "succeeded":
        raise ValueError("detection job has not succeeded")

    detection = job.get("result")
    if not isinstance(detection, dict):
        raise ValueError("detection job has no result object")

    job_payload = (
        job.get("payload")
        if isinstance(job.get("payload"), dict)
        else {}
    )
    project = normalize_project_path(job_payload.get("project", ""))
    schematic = str(job_payload.get("schematic", "")).strip()
    page = str(job_payload.get("page", "")).strip()

    detect_path = None
    context_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix="-agent-detect.json",
            encoding="utf-8",
            delete=False,
        ) as handle:
            cached_detect = {
                key: value
                for key, value in detection.items()
                if key != "planActions"
            }
            json.dump(cached_detect, handle, ensure_ascii=False)
            detect_path = Path(handle.name)

        context_info = {
            "projectPath": project,
            "projectId": str(
                job_payload.get("projectId")
                or detection.get("projectId")
                or ""
            ),
            "schematicName": schematic,
            "pageName": page,
            "available": detection.get("available", []),
        }
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix="-agent-context.json",
            encoding="utf-8",
            delete=False,
        ) as handle:
            json.dump(context_info, handle, ensure_ascii=False)
            context_path = Path(handle.name)

        script = Path(AGENT_ORCHESTRATOR_SCRIPT)
        if not script.is_file():
            raise RuntimeError(
                "agent orchestrator script not found: " + str(script)
            )

        request_text = str(
            payload.get("request")
            or "Diagnose all detected issues and propose safe repair candidates."
        ).strip()
        model_name = str(payload.get("model", "") or "").strip()
        focus_issue_id = str(
            payload.get("focusIssueId", "") or ""
        ).strip()
        max_rounds_raw = payload.get("maxToolRounds", 10)
        try:
            max_rounds = int(max_rounds_raw)
        except (TypeError, ValueError) as error:
            raise ValueError("maxToolRounds must be an integer") from error
        if max_rounds < 1 or max_rounds > 12:
            raise ValueError("maxToolRounds must be between 1 and 12")

        command = [
            sys.executable,
            "-u",
            str(script),
            "--detect-file",
            str(detect_path),
            "--context-file",
            str(context_path),
            "--request",
            request_text,
            "--max-tool-rounds",
            str(max_rounds),
        ]
        if model_name:
            command.extend(["--model", model_name])
        if focus_issue_id:
            command.extend(["--focus-issue-id", focus_issue_id])

        rules_path = Path(
            os.environ.get(
                "EDA_RULES_FILE",
                str(REPO_ROOT / "rules.json"),
            )
        )
        if rules_path.is_file():
            command.extend(["--rules-file", str(rules_path)])

        result = run_binary(
            command,
            timeout=subprocess_timeout_seconds(),
        )
    finally:
        if detect_path is not None:
            detect_path.unlink(missing_ok=True)
        if context_path is not None:
            context_path.unlink(missing_ok=True)

    data = result.get("data")
    agent_run = (
        data
        if isinstance(data, dict)
        and data.get("schemaVersion") == "agent-run-v1"
        else None
    )
    if agent_run is None:
        detail = (
            result.get("stderr")
            or result.get("stdout")
            or "agent orchestrator did not return agent-run-v1"
        )
        return {
            "ok": False,
            "jobId": job_id,
            "agentRun": None,
            "readOnly": True,
            "executionAllowed": False,
            "error": str(detail).strip(),
        }

    return {
        "ok": True,
        "jobId": job_id,
        "agentRun": agent_run,
        "readOnly": True,
        "executionAllowed": False,
    }


LOCAL_ENV_FILENAME = ".env.local"


def configured_model_key_envs():
    result = run_binary(
        [str(PROPOSE_BIN), "--list-models"],
        timeout=30,
    )
    if not result.get("ok"):
        raise RuntimeError("failed to read configured models")
    data = result.get("data")
    if not isinstance(data, dict):
        raise RuntimeError("model list returned no data")
    models = data.get("models")
    if not isinstance(models, list):
        raise RuntimeError("model list returned no models")
    envs = set()
    for model in models:
        if not isinstance(model, dict):
            continue
        env_name = str(model.get("apiKeyEnv") or "").strip()
        if env_name:
            envs.add(env_name)
    return envs


def update_local_env_file(path, env_name, value):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    pattern = re.compile(
        r"^\s*(?:export\s+)?"
        + re.escape(env_name)
        + r"\s*="
    )
    remaining = []
    if target.is_file():
        remaining = [
            line
            for line in target.read_text(
                encoding="utf-8"
            ).splitlines()
            if not pattern.match(line)
        ]
    if value:
        escaped = value.replace("'", "'\"'\"'")
        remaining.append(
            f"export {env_name}='{escaped}'"
        )
    content = ""
    if remaining:
        content = "\n".join(remaining).rstrip("\n") + "\n"
    fd, temp_name = tempfile.mkstemp(
        prefix=".env.local-",
        dir=str(target.parent),
    )
    try:
        with os.fdopen(
            fd,
            "w",
            encoding="utf-8",
            newline="\n",
        ) as handle:
            handle.write(content)
        restrict_file_to_current_user(temp_name)
        os.replace(temp_name, target)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return target


def configure_local_model_key(
    payload,
    allowed_env_names=None,
    env_path=None,
    apply_environment=True,
):
    env_name = str(
        payload.get("envName", "") or ""
    ).strip().upper()
    if not re.fullmatch(
        r"[A-Z][A-Z0-9_]{1,63}",
        env_name,
    ):
        raise ValueError("invalid API key environment name")
    allowed = (
        set(allowed_env_names)
        if allowed_env_names is not None
        else configured_model_key_envs()
    )
    if env_name not in allowed:
        raise ValueError(
            "API key environment is not used by configured models"
        )
    raw_key = payload.get("key", "")
    if not isinstance(raw_key, str):
        raise ValueError("API key must be a string")
    key = raw_key.strip()
    if (
        len(key) > 4096
        or "\n" in key
        or "\r" in key
        or "\\x00" in key
    ):
        raise ValueError("invalid API key value")
    target = (
        Path(env_path)
        if env_path
        else REPO_ROOT / LOCAL_ENV_FILENAME
    )
    update_local_env_file(target, env_name, key)
    if apply_environment:
        if key:
            os.environ[env_name] = key
        else:
            os.environ.pop(env_name, None)
    return {
        "ok": True,
        "envName": env_name,
        "configured": bool(key),
        "persistent": True,
    }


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


def run_model_comparison(payload):
    project = normalize_project_path(payload.get("project", ""))
    designator = str(payload.get("designator", "")).strip()
    request = str(payload.get("request", "")).strip()
    if not project or not designator or not request:
        raise ValueError(
            "project, designator, and request are required"
        )

    schematic = str(payload.get("schematic", "")).strip()
    page = str(payload.get("page", "")).strip()
    session = acquire_managed_headless_project(project)
    try:
        context_args = [
            str(CONTEXT_BIN),
            "--project",
            session["project"],
            "--cli",
            session["cliPath"],
        ]
        if schematic:
            context_args.extend(["--schematic", schematic])
        if page:
            context_args.extend(["--page", page])
        context_result = run_binary(
            context_args,
            timeout=web_command_timeout_seconds(),
            env=session["env"],
        )
        context_data = context_result.get("data")
        if (
            not context_result.get("ok")
            or not isinstance(context_data, dict)
            or not context_data.get("ok")
        ):
            detail = (
                context_result.get("stderr")
                or context_result.get("stdout")
                or "EDA context failed"
            )
            raise RuntimeError(
                "failed to read EDA context for model comparison: "
                + str(detail)[:500]
            )

        command = [
            str(PROPOSE_BIN),
            "--session",
            str(context_data.get("sessionId", "")),
            "--project-id",
            str(context_data.get("projectId", "")),
            "--schematic",
            str(context_data.get("schematicName", "")),
            "--page",
            str(context_data.get("pageName", "")),
            "--designator",
            designator,
            "--request",
            request,
            "--compare-all",
        ]
        return run_binary(
            command,
            timeout=600,
            env=session["env"],
        )
    finally:
        release_managed_headless_project(session)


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
    session = acquire_managed_headless_project(project)
    try:
        context_command = [
            str(CONTEXT_BIN),
            "--project",
            session["project"],
            "--cli",
            session["cliPath"],
        ]
        if schematic:
            context_command.extend(["--schematic", schematic])
        if page:
            context_command.extend(["--page", page])
        context_result = run_binary(
            context_command,
            timeout=web_command_timeout_seconds(),
            env=session["env"],
        )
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

            root = resolve_runs_root(runs_root)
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
            capture_result = run_binary(
                capture_command,
                timeout=120,
                env=session["env"],
            )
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
    finally:
        release_managed_headless_project(session)


def studio_project_key(project):
    text = normalize_project_path(project)
    path = Path(text).expanduser()
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        resolved = path
    fingerprint = str(resolved)
    try:
        info = resolved.stat()
        fingerprint += f"|{info.st_size}|{info.st_mtime_ns}"
    except OSError:
        pass
    return hashlib.sha256(
        fingerprint.encode("utf-8")
    ).hexdigest()[:24]


def studio_evidence_directory(project, runs_root):
    root = resolve_runs_root(runs_root)
    return root / "studio-evidence" / studio_project_key(project)


def empty_studio_evidence():
    return {
        "ok": True,
        "available": False,
        "source": "studio-capture",
        "generatedAtUnix": None,
        "project": {},
        "items": [],
    }


def read_studio_evidence_directory(evidence_dir, project_key):
    evidence_dir = Path(evidence_dir).resolve()
    manifest_path = evidence_dir / "manifest.json"
    try:
        if not manifest_path.is_file():
            return empty_studio_evidence()
        if manifest_path.stat().st_size > 512 * 1024:
            return empty_studio_evidence()
        manifest = json.loads(
            manifest_path.read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return empty_studio_evidence()
    if not isinstance(manifest, dict):
        return empty_studio_evidence()
    if str(manifest.get("projectKey") or "") != project_key:
        return empty_studio_evidence()

    entries = manifest.get("items")
    if not isinstance(entries, list):
        entries = []
    items = []
    for metadata in entries:
        if not isinstance(metadata, dict):
            continue
        mode = str(metadata.get("layerMode") or "").strip()
        if mode not in STUDIO_EVIDENCE_MODE_LABELS:
            continue
        filename = f"safety-evidence-{mode}.png"
        candidate = (evidence_dir / filename).resolve()
        if candidate.parent != evidence_dir or not candidate.is_file():
            continue
        try:
            size = candidate.stat().st_size
        except OSError:
            continue
        if size <= 0 or size > MAX_STUDIO_EVIDENCE_BYTES:
            continue
        try:
            image_bytes = candidate.read_bytes()
        except OSError:
            continue
        if not image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            continue
        gap = metadata.get("copperEdgeGapMm")
        required = metadata.get("requiredClearanceMm")
        overlap = metadata.get("copperOverlap")
        items.append({
            "id": mode,
            "label": STUDIO_EVIDENCE_MODE_LABELS[mode],
            "layerMode": mode,
            "imageFile": filename,
            "imageDataUrl": (
                "data:image/png;base64,"
                + base64.b64encode(image_bytes).decode("ascii")
            ),
            "byteCount": size,
            "pcbName": str(metadata.get("pcbName") or ""),
            "highVoltageNet": str(
                metadata.get("highVoltageNet") or ""
            ),
            "lowVoltageNet": str(
                metadata.get("lowVoltageNet") or ""
            ),
            "copperEdgeGapMm": (
                float(gap)
                if isinstance(gap, (int, float))
                else None
            ),
            "requiredClearanceMm": (
                float(required)
                if isinstance(required, (int, float))
                else None
            ),
            "copperOverlap": (
                overlap if isinstance(overlap, bool) else None
            ),
        })

    project = manifest.get("project")
    safe_project = {}
    if isinstance(project, dict):
        for key in ("kind", "schematicName", "pageName"):
            value = project.get(key)
            if isinstance(value, str) and value:
                safe_project[key] = value
    generated = manifest.get("generatedAtUnix")
    return {
        "ok": True,
        "available": bool(items),
        "source": "studio-capture",
        "generatedAtUnix": (
            generated
            if isinstance(generated, (int, float))
            else None
        ),
        "project": safe_project,
        "items": items,
    }


def load_studio_evidence(project, runs_root="runs"):
    normalized = normalize_project_path(project)
    if not normalized:
        raise ValueError("project is required for Studio evidence")
    key = studio_project_key(normalized)
    directory = resolve_runs_root(runs_root) / "studio-evidence" / key
    return read_studio_evidence_directory(directory, key)


def capture_studio_evidence(payload, runs_root):
    project = normalize_project_path(payload.get("project", ""))
    if not project:
        raise ValueError("project is required for visual evidence")
    issue = payload.get("issue")
    if (
        not isinstance(issue, dict)
        or issue.get("code") != "HIGH_LOW_VOLTAGE_CLEARANCE"
    ):
        raise ValueError(
            "HIGH_LOW_VOLTAGE_CLEARANCE issue is required for visual evidence"
        )
    evidence = issue.get("evidence")
    if (
        not isinstance(evidence, dict)
        or not isinstance(evidence.get("highVoltageObject"), dict)
        or not isinstance(evidence.get("lowVoltageObject"), dict)
    ):
        raise ValueError("safety evidence geometry is missing")
    mode = str(evidence.get("layerMode") or "").strip()
    if mode not in STUDIO_EVIDENCE_MODE_LABELS:
        raise ValueError("unsupported safety layer mode")
    if not CONTEXT_BIN.is_file():
        raise RuntimeError("context binary is missing")
    if not VISUAL_CAPTURE_BIN.is_file():
        raise RuntimeError("visual_capture binary is missing")

    schematic = str(payload.get("schematic", "")).strip()
    page = str(payload.get("page", "")).strip()
    session = acquire_managed_headless_project(project)
    try:
        context_command = [
            str(CONTEXT_BIN),
            "--project",
            session["project"],
            "--cli",
            session["cliPath"],
        ]
        if schematic:
            context_command.extend(["--schematic", schematic])
        if page:
            context_command.extend(["--page", page])
        context_result = run_binary(
            context_command,
            timeout=web_command_timeout_seconds(),
            env=session["env"],
        )
        context_data = context_result.get("data")
        if (
            not context_result.get("ok")
            or not isinstance(context_data, dict)
        ):
            detail = (
                context_result.get("stderr")
                or context_result.get("stdout")
                or "EDA context failed"
            )
            raise RuntimeError(
                "failed to read EDA context for visual evidence: "
                + str(detail)[:500]
            )

        key = studio_project_key(project)
        evidence_dir = (
            resolve_runs_root(runs_root) / "studio-evidence" / key
        )
        evidence_dir.mkdir(parents=True, exist_ok=True)
        final_path = evidence_dir / f"safety-evidence-{mode}.png"
        capture_path = evidence_dir / f".capture-{uuid.uuid4().hex}.png"
        manifest_path = evidence_dir / "manifest.json"
        manifest_tmp = evidence_dir / f".manifest-{uuid.uuid4().hex}.json"
        issue_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix="-studio-evidence-issue.json",
                encoding="utf-8",
                delete=False,
            ) as handle:
                json.dump(issue, handle, ensure_ascii=False)
                issue_path = Path(handle.name)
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
                str(capture_path),
            ]
            pcb_name = str(
                payload.get("pcbName")
                or issue.get("pcbName")
                or ""
            ).strip()
            if pcb_name:
                capture_command.extend(["--pcb-name", pcb_name])
            capture_result = run_binary(
                capture_command,
                timeout=min(300, max(60, web_command_timeout_seconds())),
                env=session["env"],
            )
            if (
                not capture_result.get("ok")
                or not capture_path.is_file()
            ):
                detail = (
                    capture_result.get("stderr")
                    or capture_result.get("stdout")
                    or "visual capture failed"
                )
                raise RuntimeError(str(detail)[:700])
            image_bytes = capture_path.read_bytes()
            if (
                len(image_bytes) > MAX_STUDIO_EVIDENCE_BYTES
                or not image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
            ):
                raise RuntimeError("visual capture returned an invalid PNG")
            os.replace(capture_path, final_path)

            overlap = evidence.get("copperOverlap")
            gap = evidence.get("copperEdgeGapMm")
            required = evidence.get("requiredClearanceMm")
            manifest = {
                "schemaVersion": 1,
                "projectKey": key,
                "generatedAtUnix": int(time.time()),
                "project": {
                    "kind": Path(project).suffix.lstrip(".").lower(),
                    "schematicName": str(
                        context_data.get("schematicName")
                        or schematic
                        or ""
                    ),
                    "pageName": str(
                        context_data.get("pageName")
                        or page
                        or ""
                    ),
                },
                "items": [{
                    "layerMode": mode,
                    "pcbName": pcb_name,
                    "highVoltageNet": str(
                        evidence.get("highVoltageNet") or ""
                    ),
                    "lowVoltageNet": str(
                        evidence.get("lowVoltageNet") or ""
                    ),
                    "copperEdgeGapMm": (
                        float(gap)
                        if isinstance(gap, (int, float))
                        else None
                    ),
                    "requiredClearanceMm": (
                        float(required)
                        if isinstance(required, (int, float))
                        else None
                    ),
                    "copperOverlap": (
                        overlap if isinstance(overlap, bool) else None
                    ),
                }],
            }
            manifest_tmp.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(manifest_tmp, manifest_path)
            return read_studio_evidence_directory(evidence_dir, key)
        finally:
            if issue_path is not None:
                issue_path.unlink(missing_ok=True)
            capture_path.unlink(missing_ok=True)
            manifest_tmp.unlink(missing_ok=True)
    finally:
        release_managed_headless_project(session)


def jobs_root_for(runs_root):
    return resolve_runs_root(runs_root) / ".jobs"


def spawn_detect_worker(jobs_root):
    if not JOB_WORKER_SCRIPT.is_file():
        raise RuntimeError(
            "job worker script is missing: " + str(JOB_WORKER_SCRIPT)
        )
    jobs_path = Path(jobs_root)
    jobs_path.mkdir(parents=True, exist_ok=True)
    log_path = jobs_path / "worker.log"
    with log_path.open("ab") as log_handle:
        process = subprocess.Popen(
            [
                sys.executable,
                "-u",
                str(JOB_WORKER_SCRIPT),
                "--jobs-root",
                str(jobs_path),
                "--kind",
                "detect",
                "--once",
            ],
            cwd=str(REPO_ROOT),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            **popen_group_kwargs(hide_window=True),
        )
    return process.pid


class Handler(BaseHTTPRequestHandler):
    server_version = "EDAFixerWeb/0.1"

    @property
    def runs_root(self) -> str:
        return self.server.runs_root  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):
        print(f"[web] {self.address_string()} {fmt % args}")

    def _finish_close_after_response(self):
        self.close_connection = True
        try:
            self.wfile.flush()
        except (
            BrokenPipeError,
            ConnectionResetError,
            ConnectionAbortedError,
            OSError,
        ):
            return
        try:
            self.connection.shutdown(socket.SHUT_WR)
        except OSError:
            return
        try:
            deadline = time.monotonic() + 0.2
            drained = 0
            while drained < 64 * 1024:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.connection.settimeout(remaining)
                chunk = self.connection.recv(4096)
                if not chunk:
                    break
                drained += len(chunk)
        except OSError:
            pass

    def send_json(self, value, status=200):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        close_after = bool(
            getattr(self, "_close_after_response", False)
        )
        try:
            self.send_response(status)
            self.send_header(
                "Content-Type", "application/json; charset=utf-8"
            )
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if close_after:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            if close_after:
                self._finish_close_after_response()
        except (
            BrokenPipeError,
            ConnectionResetError,
            ConnectionAbortedError,
            OSError,
        ):
            pass

    def send_text(self, value: str, status=200, content_type="text/plain; charset=utf-8"):
        body = value.encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
        except (
            BrokenPipeError,
            ConnectionResetError,
            ConnectionAbortedError,
            OSError,
        ):
            pass

    def _host_allowed(self) -> bool:
        hostname = request_hostname(self.headers.get("Host", ""))
        if not hostname:
            return False
        if not self.server.allow_network:  # type: ignore[attr-defined]
            return is_loopback_host(hostname)
        if hostname in self.server.allowed_hosts:  # type: ignore[attr-defined]
            return True
        try:
            ipaddress.ip_address(hostname)
            return True
        except ValueError:
            return False

    def require_host(self) -> bool:
        if self._host_allowed():
            return True
        self.send_json({"ok": False, "error": "Host not allowed"}, 403)
        return False

    def _auth_ok(self) -> bool:
        token = str(
            getattr(self.server, "auth_token", "") or ""
        )
        if not token:
            return True
        authorization = str(
            self.headers.get("Authorization", "") or ""
        )
        if authorization.startswith("Bearer "):
            supplied = authorization[7:].strip()
            if supplied and secrets.compare_digest(supplied, token):
                return True
        raw_cookie = str(self.headers.get("Cookie", "") or "")
        if raw_cookie:
            try:
                cookies = SimpleCookie()
                cookies.load(raw_cookie)
                morsel = cookies.get("eda_web_auth")
                if morsel and secrets.compare_digest(morsel.value, token):
                    return True
            except Exception:
                pass
        return False

    def require_auth(self) -> bool:
        if self._auth_ok():
            return True
        self.send_json({"ok": False, "error": "Unauthorized"}, 401)
        return False

    def _csrf_ok(self) -> bool:
        sec_fetch_site = str(
            self.headers.get("Sec-Fetch-Site", "") or ""
        ).strip().lower()
        if sec_fetch_site and sec_fetch_site not in {
            "same-origin",
            "none",
        }:
            return False
        origin = str(self.headers.get("Origin", "") or "").strip()
        if origin:
            try:
                parsed_origin = urlparse(origin)
            except ValueError:
                return False
            if parsed_origin.scheme not in {"http", "https"}:
                return False
            host_header = str(
                self.headers.get("Host", "") or ""
            ).strip().lower()
            if parsed_origin.netloc.lower() != host_header:
                return False
        supplied = str(
            self.headers.get("X-EDA-CSRF-Token", "") or ""
        )
        expected = str(
            getattr(self.server, "csrf_token", "") or ""
        )
        return bool(
            supplied
            and expected
            and secrets.compare_digest(supplied, expected)
        )

    def require_csrf(self) -> bool:
        if self._csrf_ok():
            return True
        self.send_json({"ok": False, "error": "Forbidden"}, 403)
        return False

    def read_json(self):
        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length or "0")
        except ValueError as error:
            self._close_after_response = True
            raise ValueError("Invalid Content-Length") from error
        if length < 0 or length > MAX_JSON_BODY_BYTES:
            self._close_after_response = True
            raise ValueError("Request body is too large")
        if length == 0:
            return {}
        content_type = str(
            self.headers.get("Content-Type", "") or ""
        ).split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._close_after_response = True
            raise ValueError(
                "Content-Type must be application/json"
            )
        data = self.rfile.read(length)
        if len(data) != length:
            raise ValueError("Incomplete request body")
        try:
            return json.loads(data.decode("utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid JSON: {error}") from error

    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        runs_root = self.runs_root

        try:
            if not self.require_host():
                return

            if parsed.path == "/studio-icon.svg":
                if self.server.auth_token:  # type: ignore[attr-defined]
                    if not self.require_auth():
                        return
                icon = WEB_DIR / "studio-icon.svg"
                if not icon.is_file():
                    self.send_json(
                        {"ok": False, "error": "Icon not found"},
                        404,
                    )
                    return
                self.send_text(
                    icon.read_text(encoding="utf-8"),
                    content_type="image/svg+xml; charset=utf-8",
                )
                return

            if parsed.path == "/studio-cover.svg":
                if self.server.auth_token:  # type: ignore[attr-defined]
                    if not self.require_auth():
                        return
                cover = WEB_DIR / "studio-cover.svg"
                if not cover.is_file():
                    self.send_json(
                        {"ok": False, "error": "Cover not found"},
                        404,
                    )
                    return
                self.send_text(
                    cover.read_text(encoding="utf-8"),
                    content_type="image/svg+xml; charset=utf-8",
                )
                return

            if parsed.path in {"/", "/studio", "/studio/"}:
                page_name = (
                    "studio.html"
                    if parsed.path.startswith("/studio")
                    else "index.html"
                )
                if self.server.auth_token:  # type: ignore[attr-defined]
                    supplied_token = query.get("token", [""])[0]
                    if supplied_token:
                        if secrets.compare_digest(
                            supplied_token,
                            self.server.auth_token,  # type: ignore[attr-defined]
                        ):
                            self.send_response(302)
                            self.send_header(
                                "Set-Cookie",
                                "eda_web_auth="
                                + self.server.auth_token  # type: ignore[attr-defined]
                                + "; HttpOnly; SameSite=Strict; Path=/",
                            )
                            preserved_query = urlencode([
                                (key, value)
                                for key, value in parse_qsl(
                                    parsed.query,
                                    keep_blank_values=True,
                                )
                                if key in {
                                    "project",
                                    "schematic",
                                    "page",
                                    "autostart",
                                    "demo",
                                    "replayJob",
                                }
                            ])
                            redirect_path = parsed.path
                            if preserved_query:
                                redirect_path += "?" + preserved_query
                            self.send_header("Location", redirect_path)
                            self.send_header("Cache-Control", "no-store")
                            self.end_headers()
                            return
                        self.send_json(
                            {"ok": False, "error": "Unauthorized"},
                            401,
                        )
                        return
                    if not self.require_auth():
                        return
                html_text = (WEB_DIR / page_name).read_text(
                    encoding="utf-8"
                )
                meta = (
                    '<meta name="eda-csrf-token" content="'
                    + html_lib.escape(self.server.csrf_token, quote=True)
                    + '">'
                )
                if "</head>" in html_text:
                    html_text = html_text.replace(
                        "</head>", meta + "\n</head>", 1
                    )
                else:
                    html_text = meta + "\n" + html_text
                self.send_text(
                    html_text,
                    content_type="text/html; charset=utf-8",
                )
                return

            if parsed.path == "/api/health":
                self.send_json({"ok": True})
                return

            if parsed.path.startswith("/api/"):
                if not self.require_auth() or not self.require_csrf():
                    return

            if parsed.path == "/api/update/release":
                update_state = UPDATE_MANAGER.status()
                manifest = update_state.get("manifest") or {}
                location = release_page_url(str(manifest.get("tag") or ""))
                self.send_response(302)
                self.send_header("Location", location)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return

            if parsed.path == "/api/update/status":
                trigger_update = query.get("check", [""])[0].strip().lower() in {"1", "true", "yes"}
                self.send_json({"ok": True, "update": UPDATE_MANAGER.status(trigger_check=trigger_update)})
                return

            if parsed.path == "/api/detect/jobs":
                job_id = query.get("jobId", [""])[0]
                if not job_id:
                    self.send_json(
                        {"ok": False, "error": "jobId is required"},
                        400,
                    )
                    return
                store = JobStore(jobs_root_for(self.runs_root))
                job = store.get(job_id)
                if job is None:
                    self.send_json(
                        {"ok": False, "error": "Job not found"},
                        404,
                    )
                    return
                self.send_json({"ok": True, "job": job})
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
        lock_acquired = False
        project_lock = None
        try:
            if not self.require_host():
                return
            if not self.require_auth():
                return
            if not self.require_csrf():
                return
            payload = self.read_json()
            if parsed.path == "/api/studio/resolve-drop":
                name = normalize_studio_drop_name(
                    payload.get("name", "")
                )
                kind = str(
                    payload.get("kind", "file")
                ).strip().lower()
                candidates = resolve_studio_drop_project(
                    name,
                    payload.get("size"),
                    kind,
                )
                if len(candidates) == 1:
                    self.send_json(
                        {"ok": True, "resolved": candidates[0]}
                    )
                    return
                if not candidates:
                    self.send_json(
                        {
                            "ok": False,
                            "error": (
                                "未在受控工程目录中找到同名工程。"
                                "请粘贴完整 WSL 路径，或将工程放到"
                                "仓库 build 目录或桌面后重试。"
                            ),
                        },
                        404,
                    )
                    return
                self.send_json(
                    {
                        "ok": False,
                        "error": (
                            "找到多个同名工程，无法自动选择。"
                            "请粘贴完整 WSL 路径。"
                        ),
                    },
                    409,
                )
                return

            self.server.operation_lock.acquire()  # type: ignore[attr-defined]
            lock_acquired = True
            project_lock = acquire_project_lock(
                parsed.path,
                payload,
                runs_root=self.runs_root,
            )

            if parsed.path == "/api/detect/jobs":
                project = normalize_project_path(
                    payload.get("project", "")
                )
                if not project:
                    raise ValueError("Project path is required")
                jobs_root = jobs_root_for(self.runs_root)
                store = JobStore(jobs_root)
                job_id = store.enqueue(
                    "detect",
                    {
                        "project": project,
                        "schematic": str(
                            payload.get("schematic", "")
                        ).strip(),
                        "page": str(payload.get("page", "")).strip(),
                        "skipDrc": bool(
                            payload.get("skipDrc", False)
                        ),
                    },
                )
                worker_pid = spawn_detect_worker(jobs_root)
                self.send_json(
                    {
                        "ok": True,
                        "jobId": job_id,
                        "workerPid": worker_pid,
                    }
                )
                return

            if parsed.path == "/api/detect/jobs/cancel":
                job_id = str(payload.get("jobId", "")).strip()
                if not job_id:
                    raise ValueError("jobId is required")
                store = JobStore(jobs_root_for(self.runs_root))
                try:
                    job = store.request_cancel(job_id)
                except KeyError:
                    self.send_json(
                        {"ok": False, "error": "Job not found"},
                        404,
                    )
                    return
                self.send_json({"ok": True, "job": job})
                return

            if parsed.path == "/api/studio-evidence":
                project = normalize_project_path(
                    payload.get("project", "")
                )
                self.send_json(
                    load_studio_evidence(project, self.runs_root)
                )
                return

            if parsed.path == "/api/studio-evidence/capture":
                self.send_json(
                    capture_studio_evidence(payload, self.runs_root)
                )
                return

            if parsed.path == "/api/models":
                result = run_binary(
                    [str(PROPOSE_BIN), "--list-models"],
                    timeout=30,
                )
                data = result.get("data")
                if (
                    isinstance(data, dict)
                    and isinstance(data.get("models"), list)
                ):
                    for model in data["models"]:
                        if not isinstance(model, dict):
                            continue
                        env_name = str(
                            model.get("apiKeyEnv") or ""
                        ).strip()
                        model["apiKeyConfigured"] = (
                            True
                            if not env_name
                            else bool(os.environ.get(env_name))
                        )
                self.send_json(result)
                return

            if parsed.path == "/api/model-compare":
                self.send_json(
                    run_model_comparison(payload)
                )
                return

            if parsed.path == "/api/update/check":
                self.send_json(
                    {
                        "ok": True,
                        "update": UPDATE_MANAGER.start_check(force=True),
                    }
                )
                return

            if parsed.path == "/api/update/download":
                self.send_json(
                    {
                        "ok": True,
                        "update": UPDATE_MANAGER.start_download(),
                    }
                )
                return

            if parsed.path == "/api/update/install":
                snapshot = UPDATE_MANAGER.status()
                if snapshot.get("phase") != "ready":
                    self.send_json(
                        {"ok": False, "error": "当前没有已下载并校验完成的更新。"},
                        409,
                    )
                    return

                store = JobStore(jobs_root_for(self.runs_root))
                active_jobs = (
                    store.list_jobs(limit=50, status="running")
                    + store.list_jobs(limit=50, status="queued")
                )
                if active_jobs:
                    self.send_json(
                        {"ok": False, "error": "当前仍有检测任务运行，请等待任务完成后再安装更新。"},
                        409,
                    )
                    return

                try:
                    UPDATE_MANAGER.mark_installing()
                    launch_staged_update(REPO_ROOT, snapshot.get("staged"))
                except Exception as error:
                    detail = str(error).strip() or "无法启动更新安装程序。"
                    UPDATE_MANAGER.mark_install_failed(detail)
                    self.send_json({"ok": False, "error": detail}, 409)
                    return

                self.send_json(
                    {
                        "ok": True,
                        "restarting": True,
                        "update": UPDATE_MANAGER.status(),
                    }
                )
                try:
                    self.wfile.flush()
                except OSError:
                    pass
                exit_timer = threading.Timer(0.8, lambda: os._exit(0))
                exit_timer.daemon = True
                exit_timer.start()
                return

            if parsed.path == "/api/studio-local-key":
                self.send_json(
                    configure_local_model_key(payload)
                )
                return

            if parsed.path == "/api/agent-run":
                response = run_studio_agent(
                    payload,
                    self.runs_root,
                )
                self.send_json(
                    response,
                    200 if response.get("ok") else 502,
                )
                return

            if parsed.path == "/api/studio-agent-context":
                self.send_json(
                    cache_studio_job_context(
                        payload,
                        self.runs_root,
                    )
                )
                return

            if parsed.path == "/api/decide":
                issue = payload.get("issue")
                if not isinstance(issue, dict):
                    raise ValueError("issue object is required")
                if not issubclass(type(issue.get("code")), str) or not issue.get("code"):
                    raise ValueError("issue.code is required")
                request_text = str(payload.get("request", "")).strip()
                model_name = str(payload.get("model", "")).strip()
                runs_root = self.runs_root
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
                runs_root = self.runs_root
                self.send_json(
                    run_agent_plan(payload, runs_root)
                )
                return

            if parsed.path == "/api/agent-plan-fill":
                runs_root = self.runs_root
                self.send_json(
                    fill_missing_agent_decisions(
                        payload, runs_root
                    )
                )
                return

            if parsed.path == "/api/agent-reflection":
                runs_root = self.runs_root
                self.send_json(
                    run_agent_reflection(payload, runs_root)
                )
                return

            if parsed.path == "/api/visual-review":
                runs_root = self.runs_root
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

                detect_result = run_binary(
                    detect_args,
                    timeout=web_command_timeout_seconds(),
                )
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
                            self.runs_root,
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

                runs_root = self.runs_root
                record = {
                    "recordId": None,
                    "createdAtUnix": int(time.time()),
                    "issue": {
                        "code": issue.get("code", ""),
                        "designator": issue.get("designator", ""),
                        "fingerprint": issue.get("fingerprint", ""),
                        "pcbName": issue.get("pcbName", ""),
                        "pcbUuid": issue.get("pcbUuid", ""),
                        "pcbScope": issue.get("pcbScope", ""),
                        "baseFingerprint": issue.get(
                            "baseFingerprint", ""
                        ),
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

                plan_result = run_fix(plan_args, runs_root)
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

                execution_result = run_fix(execution_args, runs_root)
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
                runs_root = self.runs_root
                result = run_fix(args, runs_root)
                data = result.get("data")
                run_dir = None
                state = {}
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
                if isinstance(data, dict) and run_dir is not None:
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

                runs_root = self.runs_root
                self.send_json(run_fix(args, runs_root))
                return

            if parsed.path == "/api/rollback":
                run_id = str(payload.get("runId", "latest")).strip() or "latest"
                runs_root = self.runs_root
                self.send_json(
                    run_fix(["--rollback", run_id], runs_root)
                )
                return

            self.send_json({"ok": False, "error": "Not found"}, 404)
        except ProjectLockTimeout as error:
            self.send_json({"ok": False, "error": str(error)}, 409)
        except Exception as error:
            self.send_json({"ok": False, "error": str(error)}, 400)
        finally:
            if project_lock is not None:
                project_lock.release()
            if lock_acquired:
                self.server.operation_lock.release()  # type: ignore[attr-defined]


def main():
    load_local_env(REPO_ROOT / LOCAL_ENV_FILENAME)
    parser = argparse.ArgumentParser(description="Local EDA Fixer web console")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--runs-root",
        default=os.environ.get("EDA_RUNS_ROOT", str(REPO_ROOT / "runs")),
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("EDA_WEB_TOKEN", ""),
        help=(
            "Bearer/cookie token required when listening on a "
            "non-loopback address"
        ),
    )
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help=(
            "Additional allowed Host header value for non-loopback "
            "listeners; may be repeated or supplied through "
            "EDA_WEB_ALLOWED_HOSTS"
        ),
    )
    parser.add_argument("--ready-file", default="")
    parser.add_argument("--open-browser", action="store_true")
    parser.add_argument("--open-path", default="/studio?demo=1")
    args = parser.parse_args()
    env_allowed_hosts = [
        value.strip()
        for value in os.environ.get(
            "EDA_WEB_ALLOWED_HOSTS", ""
        ).split(",")
        if value.strip()
    ]
    if not is_loopback_host(args.host) and not args.token:
        parser.error(
            "non-loopback --host requires --token or EDA_WEB_TOKEN"
        )

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    actual_port = int(server.server_address[1])
    configure_server(
        server,
        host=args.host,
        runs_root=args.runs_root,
        auth_token=args.token,
        allowed_hosts=[
            *args.allowed_host,
            *env_allowed_hosts,
        ],
    )
    if args.ready_file:
        ready_path = Path(args.ready_file)
        ready_path.parent.mkdir(parents=True, exist_ok=True)
        ready_tmp = ready_path.with_name(ready_path.name + '.tmp')
        ready_url = (
            f"http://127.0.0.1:{actual_port}/studio?demo=1"
        )
        ready_tmp.write_text(ready_url + '\n', encoding='utf-8')
        os.replace(ready_tmp, ready_path)

    if args.open_browser:
        open_host = (
            "127.0.0.1"
            if args.host in {"0.0.0.0", "::"}
            else args.host
        )
        if ":" in open_host and not open_host.startswith("["):
            open_host = f"[{open_host}]"
        open_path = str(args.open_path or "/studio?demo=1").strip()
        if not open_path.startswith("/"):
            open_path = "/" + open_path
        open_url = f"http://{open_host}:{actual_port}{open_path}"
        if args.token:
            open_parts = urlparse(open_url)
            open_query = parse_qsl(
                open_parts.query,
                keep_blank_values=True,
            )
            open_query.append(("token", args.token))
            open_url = open_parts._replace(
                query=urlencode(open_query)
            ).geturl()

        def launch_browser():
            try:
                webbrowser.open(open_url)
            except Exception:
                pass

        browser_timer = threading.Timer(0.4, launch_browser)
        browser_timer.daemon = True
        browser_timer.start()

    print(f"EDA Fixer web console: http://{args.host}:{actual_port}")
    print(f"Repository: {REPO_ROOT}")
    print(f"Runs root: {server.runs_root}")  # type: ignore[attr-defined]
    if server.allow_network:  # type: ignore[attr-defined]
        print(
            "Network access enabled with token authentication. "
            "Open the console with ?token=<EDA_WEB_TOKEN> once to "
            "establish the HttpOnly session cookie."
        )
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if args.ready_file:
            Path(args.ready_file).unlink(missing_ok=True)
        server.server_close()


if __name__ == "__main__":
    main()
