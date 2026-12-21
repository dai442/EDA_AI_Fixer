#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

if os.name == "nt":
    import ctypes
    import msvcrt
    import threading
    from ctypes import wintypes
else:
    import fcntl


class ProjectLockTimeout(RuntimeError):
    pass


def _ascii_lower(value: str) -> str:
    return "".join(
        chr(ord(ch) + 32) if "A" <= ch <= "Z" else ch
        for ch in value
    )


def normalize_project(project: str) -> str:
    resolved = Path(project).expanduser().resolve()
    if resolved.is_file() and resolved.suffix.lower() == ".eprj3":
        return str(resolved.parent)
    return str(resolved)


def default_lock_root() -> Path:
    override = os.environ.get("EDA_FIXER_LOCK_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        return Path(tempfile.gettempdir()) / "eda-fixer-locks"
    return Path(tempfile.gettempdir()) / f"eda-fixer-locks-{os.getuid()}"


def lock_identity(project: str) -> str:
    normalized = normalize_project(project)
    if os.name == "nt":
        return _ascii_lower(Path(normalized).as_posix())
    return normalized


def lock_digest(value: str) -> str:
    result = 14695981039346656037
    for byte in str(value).encode("utf-8"):
        result ^= byte
        result = (result * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return f"{result:016x}"


def project_lock_key(project: str) -> str:
    return lock_digest(lock_identity(project))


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


if os.name == "nt":
    _LOCKFILE_FAIL_IMMEDIATELY = 0x00000001
    _LOCKFILE_EXCLUSIVE_LOCK = 0x00000002
    _WINDOWS_LOCK_OFFSET = 0x00100000
    _ERROR_LOCK_VIOLATION = 33
    _ERROR_IO_PENDING = 997
    _BUSY_ERRORS = {_ERROR_LOCK_VIOLATION, _ERROR_IO_PENDING}

    class _OVERLAPPED(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_size_t),
            ("InternalHigh", ctypes.c_size_t),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.LockFileEx.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_OVERLAPPED),
    ]
    _kernel32.LockFileEx.restype = wintypes.BOOL
    _kernel32.UnlockFileEx.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_OVERLAPPED),
    ]
    _kernel32.UnlockFileEx.restype = wintypes.BOOL

    _WINDOWS_LOCK_REGISTRY: dict[str, dict[str, Any]] = {}
    _WINDOWS_LOCK_REGISTRY_GUARD = threading.Lock()

    def _windows_registry_key(path: Path) -> str:
        return _ascii_lower(path.resolve().as_posix())

    def _windows_try_lock(file_obj: Any, shared: bool) -> tuple[bool, int]:
        handle = msvcrt.get_osfhandle(file_obj.fileno())
        overlapped = _OVERLAPPED()
        overlapped.Offset = _WINDOWS_LOCK_OFFSET
        flags = _LOCKFILE_FAIL_IMMEDIATELY
        if not shared:
            flags |= _LOCKFILE_EXCLUSIVE_LOCK

        ok = _kernel32.LockFileEx(
            wintypes.HANDLE(handle),
            flags,
            0,
            1,
            0,
            ctypes.byref(overlapped),
        )
        if ok:
            return True, 0
        return False, ctypes.get_last_error()

    def _windows_unlock(file_obj: Any) -> None:
        handle = msvcrt.get_osfhandle(file_obj.fileno())
        overlapped = _OVERLAPPED()
        overlapped.Offset = _WINDOWS_LOCK_OFFSET
        _kernel32.UnlockFileEx(
            wintypes.HANDLE(handle),
            0,
            1,
            0,
            ctypes.byref(overlapped),
        )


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
        self._file: Any = None
        self._windows_registered_key: str | None = None
        self.metadata: dict[str, Any] = {}

    def _read_current(self) -> str:
        if self._file is None:
            return ""
        try:
            self._file.seek(0)
            return self._file.read().strip()
        except OSError:
            return ""

    def _acquire_posix(self) -> None:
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
                return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    current = self._read_current()
                    self._file.close()
                    self._file = None
                    raise ProjectLockTimeout(
                        "project lock busy: "
                        + self.project
                        + "; holder="
                        + (current or "unknown")
                    )
                time.sleep(self.poll_interval)

    def _acquire_windows(self) -> None:
        deadline = time.monotonic() + self.timeout
        self._file = self.path.open("a+", encoding="utf-8")
        registry_key = _windows_registry_key(self.path)

        while True:
            with _WINDOWS_LOCK_REGISTRY_GUARD:
                state = _WINDOWS_LOCK_REGISTRY.get(registry_key)
                if state is None:
                    state = {"shared": 0, "exclusive": False}

                compatible = (
                    not state["exclusive"]
                    if self.mode == "shared"
                    else not state["exclusive"] and state["shared"] == 0
                )

                if compatible:
                    acquired, error = _windows_try_lock(
                        self._file,
                        shared=self.mode == "shared",
                    )
                    if acquired:
                        if self.mode == "shared":
                            state["shared"] += 1
                        else:
                            state["exclusive"] = True
                        _WINDOWS_LOCK_REGISTRY[registry_key] = state
                        self._windows_registered_key = registry_key
                        return

                    if error not in _BUSY_ERRORS:
                        self._file.close()
                        self._file = None
                        raise OSError(
                            error,
                            f"LockFileEx failed: {ctypes.FormatError(error)}",
                        )

            if time.monotonic() >= deadline:
                current = self._read_current()
                self._file.close()
                self._file = None
                raise ProjectLockTimeout(
                    "project lock busy: "
                    + self.project
                    + "; holder="
                    + (current or "unknown")
                )

            time.sleep(self.poll_interval)

    def _write_metadata(self) -> None:
        self.metadata = {
            "schemaVersion": 1,
            "state": "locked",
            "project": self.project,
            "mode": self.mode,
            "owner": self.owner,
            "pid": os.getpid(),
            "acquiredAtUnix": int(time.time()),
        }

        try:
            self._file.seek(0)
            self._file.truncate()
            self._file.write(
                json.dumps(
                    self.metadata,
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n"
            )
            self._file.flush()
            os.fsync(self._file.fileno())
        except OSError:
            if not (os.name == "nt" and self.mode == "shared"):
                raise

    def acquire(self) -> "ProjectLock":
        if os.name == "nt":
            self._acquire_windows()
        else:
            self._acquire_posix()

        try:
            self._write_metadata()
        except Exception:
            self.release()
            raise
        return self

    def release(self) -> None:
        if self._file is None:
            return

        file_obj = self._file
        self._file = None

        try:
            if os.name == "nt":
                _windows_unlock(file_obj)
            else:
                fcntl.flock(file_obj.fileno(), fcntl.LOCK_UN)
        finally:
            try:
                file_obj.close()
            finally:
                if os.name == "nt" and self._windows_registered_key:
                    registry_key = self._windows_registered_key
                    self._windows_registered_key = None
                    with _WINDOWS_LOCK_REGISTRY_GUARD:
                        state = _WINDOWS_LOCK_REGISTRY.get(registry_key)
                        if state is not None:
                            if self.mode == "shared":
                                if state["shared"] > 0:
                                    state["shared"] -= 1
                            else:
                                state["exclusive"] = False

                            if not state["exclusive"] and state["shared"] == 0:
                                _WINDOWS_LOCK_REGISTRY.pop(registry_key, None)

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
    parser.add_argument("--lock-root", default="")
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
