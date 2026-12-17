#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


class ProjectLockTimeout(RuntimeError):
    pass


def normalize_project(project: str) -> str:
    resolved = Path(project).expanduser().resolve()
    if resolved.is_file() and resolved.suffix.lower() == ".eprj3":
        return str(resolved.parent)
    return str(resolved)


def default_lock_root() -> Path:
    override = os.environ.get("EDA_FIXER_LOCK_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path(tempfile.gettempdir()) / f"eda-fixer-locks-{os.getuid()}"


def lock_digest(value: str) -> str:
    result = 14695981039346656037
    for byte in str(value).encode("utf-8"):
        result ^= byte
        result = (result * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return f"{result:016x}"


def project_lock_key(project: str) -> str:
    return lock_digest(normalize_project(project))


def project_lock_path(project: str, lock_root: str | Path) -> Path:
    root = Path(lock_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{project_lock_key(project)}.lock"


def read_lock_metadata(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


class ProjectLock:
    def __init__(
        self,
        project: str,
        lock_root: str | Path,
        mode: str = "exclusive",
        owner: str = "",
        timeout: float = 0.0,
        poll_interval: float = 0.05,
    ) -> None:
        if mode not in {"shared", "exclusive"}:
            raise ValueError("mode must be shared or exclusive")
        self.project = normalize_project(project)
        self.path = project_lock_path(self.project, lock_root)
        self.mode = mode
        self.owner = str(owner or "")
        self.timeout = max(0.0, float(timeout))
        self.poll_interval = max(0.01, float(poll_interval))
        self._file = None
        self.metadata: dict[str, Any] = {}

    def acquire(self) -> "ProjectLock":
        flags = (
            fcntl.LOCK_SH
            if self.mode == "shared"
            else fcntl.LOCK_EX
        )
        deadline = time.monotonic() + self.timeout
        self._file = self.path.open("a+", encoding="utf-8")
        while True:
            try:
                fcntl.flock(
                    self._file.fileno(),
                    flags | fcntl.LOCK_NB,
                )
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    self._file.seek(0)
                    current = self._file.read().strip()
                    self._file.close()
                    self._file = None
                    raise ProjectLockTimeout(
                        "project lock busy: "
                        + self.project
                        + "; holder="
                        + (current or "unknown")
                    )
                time.sleep(self.poll_interval)

        self.metadata = {
            "schemaVersion": 1,
            "state": "locked",
            "project": self.project,
            "mode": self.mode,
            "owner": self.owner,
            "pid": os.getpid(),
            "acquiredAtUnix": int(time.time()),
        }
        self._file.seek(0)
        self._file.truncate()
        self._file.write(
            json.dumps(self.metadata, ensure_ascii=False, indent=2)
            + "\n"
        )
        self._file.flush()
        os.fsync(self._file.fileno())
        return self

    def release(self) -> None:
        if self._file is None:
            return
        try:
            fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
        finally:
            try:
                self._file.close()
            finally:
                self._file = None

    def __enter__(self) -> "ProjectLock":
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.release()
        return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Acquire a cross-process project lock."
    )
    parser.add_argument("--project", required=True)
    parser.add_argument(
        "--lock-root",
        default="",
    )
    parser.add_argument(
        "--mode",
        choices=("shared", "exclusive"),
        default="exclusive",
    )
    parser.add_argument("--owner", default="")
    parser.add_argument("--timeout", type=float, default=0.0)
    args = parser.parse_args()
    lock = ProjectLock(
        args.project,
        args.lock_root or default_lock_root(),
        mode=args.mode,
        owner=args.owner,
        timeout=args.timeout,
    )
    try:
        lock.acquire()
    except ProjectLockTimeout as error:
        print(str(error), file=sys.stderr)
        return 2
    try:
        print(
            json.dumps(
                lock.metadata,
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    finally:
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
