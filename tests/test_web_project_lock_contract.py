#!/usr/bin/env python3
import importlib.util
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "web" / "server.py"
SPEC = importlib.util.spec_from_file_location("web_server_lock", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


source = SCRIPT.read_text(encoding="utf-8")
for marker in (
    "from project_lock import",
    "def acquire_project_lock(",
    "ProjectLockTimeout",
    "project_lock.release()",
    "409",
):
    assert marker in source, marker

assert MODULE.project_lock_mode("/api/detect") == "shared"
assert MODULE.project_lock_mode("/api/apply") == "exclusive"
assert MODULE.project_lock_mode("/api/plan") == "exclusive"

with tempfile.TemporaryDirectory() as temp_dir:
    root = Path(temp_dir)
    project = root / "board.epro2"
    project.write_bytes(b"board")
    lock_root = root / "locks"

    shared = MODULE.acquire_project_lock(
        "/api/detect",
        {"project": str(project)},
        lock_root=lock_root,
    )
    assert shared is not None
    assert shared.mode == "shared"

    try:
        MODULE.acquire_project_lock(
            "/api/apply",
            {"project": str(project)},
            lock_root=lock_root,
        )
    except MODULE.ProjectLockTimeout:
        pass
    else:
        raise AssertionError("exclusive lock must be blocked by shared lock")

    shared.release()

    exclusive = MODULE.acquire_project_lock(
        "/api/apply",
        {"project": str(project)},
        lock_root=lock_root,
    )
    assert exclusive is not None
    assert exclusive.mode == "exclusive"
    exclusive.release()

    assert MODULE.acquire_project_lock(
        "/api/apply",
        {},
        lock_root=lock_root,
    ) is None

print("web project lock contract tests passed")
