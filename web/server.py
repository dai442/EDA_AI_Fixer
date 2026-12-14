#!/usr/bin/env python3
"""Local-only web console for EDA Fixer.

The server intentionally shells out to the existing eda-fixer CLI. It does
not implement a second repair engine and it never edits project files.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEB_DIR.parent
FIX_BIN = REPO_ROOT / "build" / "eda-fixer"
CONTEXT_BIN = REPO_ROOT / "build" / "context"
DETECT_BIN = REPO_ROOT / "build" / "detect"
PROPOSE_BIN = REPO_ROOT / "build" / "propose"
DECIDE_BIN = REPO_ROOT / "build" / "decide"
DETECT_ALL = REPO_ROOT / "scripts" / "detect_all.py"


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
                project = str(payload.get("project", "")).strip()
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
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    suffix=".json",
                    encoding="utf-8",
                    delete=False,
                ) as handle:
                    json.dump(issue, handle, ensure_ascii=False)
                    issue_path = Path(handle.name)

                try:
                    command = [
                        str(DECIDE_BIN),
                        "--issue-file",
                        str(issue_path),
                    ]
                    if request_text:
                        command.extend(["--request", request_text])
                    if model_name:
                        command.extend(["--model", model_name])
                    result = run_binary(command, timeout=180)
                finally:
                    issue_path.unlink(missing_ok=True)

                self.send_json(result)
                return

            if parsed.path == "/api/detect":
                project = str(payload.get("project", "")).strip()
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
                detect_result["data"] = detect_data
                detect_result["ok"] = bool(detect_data.get("ok"))
                self.send_json(detect_result)
                return

            if parsed.path == "/api/plan":
                project = str(payload.get("project", "")).strip()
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
