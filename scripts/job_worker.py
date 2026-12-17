#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any


SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from job_store import JobStore
from project_lock import (
    ProjectLock,
    ProjectLockTimeout,
    default_lock_root,
)


DEFAULT_DETECT_SCRIPT = SCRIPTS_DIR / "detect_all.py"
PCB_START_RE = re.compile(r"第\s*(\d+)(?:/(\d+))?\s*块\s*PCB")
PCB_DONE_RE = re.compile(
    r"第\s*(\d+)\s*块\s*PCB\s*完成.*?共\s*(\d+)\s*块"
)


def parse_json_output(text: str) -> Any:
    decoder = json.JSONDecoder()
    for index, character in enumerate(text or ""):
        if character != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
            return value
        except json.JSONDecodeError:
            continue
    return None


def _run_detect_job_unlocked(
    store: JobStore,
    job: dict[str, Any],
    detect_script: str | Path | None = None,
    cancel_grace: float = 5.0,
) -> dict[str, Any] | None:
    job_id = str(job["id"])
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    project = str(payload.get("project") or "").strip()
    if not project:
        return store.fail(job_id, "project is required")
    script = (
        Path(detect_script).expanduser().resolve()
        if detect_script
        else DEFAULT_DETECT_SCRIPT
    )
    if not script.is_file():
        return store.fail(job_id, f"detect script not found: {script}")

    command = [
        sys.executable,
        "-u",
        str(script),
        "--project",
        project,
        "--stream-progress",
    ]
    schematic = str(payload.get("schematic") or "").strip()
    page = str(payload.get("page") or "").strip()
    if schematic:
        command.extend(["--schematic", schematic])
    if page:
        command.extend(["--page", page])
    if bool(payload.get("skipDrc", False)):
        command.append("--skip-drc")

    store.update_progress(job_id, "starting", 0.02, "starting detection")
    try:
        process = subprocess.Popen(
            command,
            cwd=str(ROOT),
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as error:
        return store.fail(job_id, f"unable to start detect worker: {error}")

    stdout_chunks: list[str] = []
    stderr_lines: list[str] = []
    state = {
        "phase": "detecting",
        "progress": 0.02,
        "last_emit": 0.0,
    }
    state_lock = threading.Lock()

    def read_stdout() -> None:
        if process.stdout is not None:
            stdout_chunks.append(process.stdout.read() or "")

    def read_stderr() -> None:
        if process.stderr is None:
            return
        for raw_line in process.stderr:
            line = raw_line.strip()
            if not line:
                continue
            stderr_lines.append(line)
            text = line
            if text.startswith("[detect-all] "):
                text = text[len("[detect-all] "):]
            now = time.monotonic()
            with state_lock:
                phase = state["phase"]
                progress = state["progress"]
                last_emit = state["last_emit"]
                emit = False
                done_match = PCB_DONE_RE.search(text)
                start_match = PCB_START_RE.search(text)
                if done_match:
                    completed = int(done_match.group(1))
                    total = int(done_match.group(2))
                    if total > 0:
                        progress = max(
                            progress,
                            0.1 + 0.75 * min(completed, total) / total,
                        )
                    phase = "detecting-pcb"
                    emit = True
                elif "正在合并检测结果" in text:
                    phase = "merging"
                    progress = max(progress, 0.9)
                    emit = True
                elif start_match:
                    phase = "detecting-pcb"
                    emit = now - last_emit >= 2.0
                else:
                    emit = now - last_emit >= 8.0
                if emit:
                    state["phase"] = phase
                    state["progress"] = progress
                    state["last_emit"] = now
            if emit:
                store.update_progress(job_id, phase, progress, text)
            print(f"[job:{job_id}] {text}", flush=True)

    stdout_thread = threading.Thread(target=read_stdout, daemon=True)
    stderr_thread = threading.Thread(target=read_stderr, daemon=True)
    stdout_thread.start()
    stderr_thread.start()

    cancelled = False
    last_heartbeat = 0.0
    while process.poll() is None:
        now = time.monotonic()
        if now - last_heartbeat >= 2.0:
            store.heartbeat(job_id)
            last_heartbeat = now
        current = store.get(job_id)
        if current and current.get("cancel_requested"):
            cancelled = True
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=max(0.1, float(cancel_grace)))
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
            break
        time.sleep(0.2)

    try:
        process.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
    stdout_thread.join(timeout=5.0)
    stderr_thread.join(timeout=5.0)

    current = store.get(job_id)
    if cancelled or (current and current.get("cancel_requested")):
        return store.mark_cancelled(job_id, "cancelled while running")

    stdout_text = "".join(stdout_chunks)
    stderr_text = "\n".join(stderr_lines)
    if process.returncode != 0:
        detail = (stderr_text or stdout_text).strip()[-1200:]
        return store.fail(
            job_id,
            f"detect worker failed with exit code {process.returncode}: {detail}",
        )

    result = parse_json_output(stdout_text)
    if not isinstance(result, dict) or not result.get("ok"):
        detail = (stderr_text or stdout_text).strip()[-1200:]
        return store.fail(job_id, f"detect returned invalid result: {detail}")
    return store.complete(job_id, result)


def run_detect_job(
    store: JobStore,
    job: dict[str, Any],
    detect_script: str | Path | None = None,
    cancel_grace: float = 5.0,
) -> dict[str, Any] | None:
    job_id = str(job["id"])
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    project = str(payload.get("project") or "").strip()
    if not project:
        return store.fail(job_id, "project is required")
    lock = ProjectLock(
        project,
        default_lock_root(),
        mode="shared",
        owner="detect-worker",
        timeout=2.0,
    )
    try:
        lock.acquire()
    except ProjectLockTimeout as error:
        return store.fail(job_id, str(error))
    try:
        return _run_detect_job_unlocked(
            store,
            job,
            detect_script=detect_script,
            cancel_grace=cancel_grace,
        )
    finally:
        lock.release()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Consume durable background jobs."
    )
    parser.add_argument(
        "--jobs-root",
        default=str(ROOT / "build" / "jobs"),
    )
    parser.add_argument("--kind", default="detect")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--detect-script", default="")
    parser.add_argument("--poll-interval", type=float, default=1.0)
    args = parser.parse_args()

    store = JobStore(args.jobs_root)
    store.recover_orphaned(requeue_kinds={"detect"})
    while True:
        job = store.claim_next(args.kind)
        if job is None:
            if args.once:
                return 0
            time.sleep(max(0.2, args.poll_interval))
            continue
        try:
            if args.kind == "detect":
                run_detect_job(
                    store,
                    job,
                    detect_script=args.detect_script or None,
                )
            else:
                store.fail(
                    job["id"],
                    f"unsupported job kind: {args.kind}",
                )
        except Exception as error:
            store.fail(job["id"], f"worker exception: {error}")
        if args.once:
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
