#!/usr/bin/env python3
import importlib.util
import json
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


assert "def resolve_run_project(" in source
assert "runs_root=self.runs_root" in source

with tempfile.TemporaryDirectory() as temp_dir:
    root = Path(temp_dir)
    project = root / "board.epro2"
    project.write_bytes(b"board")
    runs_root = root / "runs"
    run_dir = runs_root / "run-1"
    run_dir.mkdir(parents=True)
    (run_dir / "state.json").write_text(
        json.dumps({"project": str(project)}),
        encoding="utf-8",
    )
    assert MODULE.resolve_run_project(runs_root, "run-1") == str(project)

    rollback_lock = MODULE.acquire_project_lock(
        "/api/rollback",
        {"runId": "run-1"},
        lock_root=root / "locks",
        runs_root=runs_root,
    )
    assert rollback_lock is not None
    assert rollback_lock.project == str(project.resolve())
    assert rollback_lock.mode == "exclusive"

    try:
        MODULE.acquire_project_lock(
            "/api/apply",
            {"project": str(project)},
            lock_root=root / "locks",
        )
    except MODULE.ProjectLockTimeout:
        pass
    else:
        raise AssertionError("rollback lock must protect the project")

    rollback_lock.release()

    empty_run = runs_root / "run-2"
    empty_run.mkdir()
    fallback = MODULE.acquire_project_lock(
        "/api/rollback",
        {"runId": "run-2"},
        lock_root=root / "locks",
        runs_root=runs_root,
    )
    assert fallback is not None
    fallback.release()

    assert MODULE.acquire_project_lock(
        "/api/rollback",
        {"runId": "../escape"},
        lock_root=root / "locks",
        runs_root=runs_root,
    ) is None

print("web project lock contract tests passed")
