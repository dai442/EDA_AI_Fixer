#!/usr/bin/env python3
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "project_lock.py"
SPEC = importlib.util.spec_from_file_location("project_lock", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def child_script(project, lock_root, mode, timeout):
    return """
import importlib.util
spec = importlib.util.spec_from_file_location(
    "project_lock", %r
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
try:
    with mod.ProjectLock(
        %r,
        %r,
        mode=%r,
        owner="child",
        timeout=%r,
    ):
        print("acquired")
except mod.ProjectLockTimeout:
    print("timeout")
""" % (
        str(MODULE.__file__),
        str(project),
        str(lock_root),
        mode,
        timeout,
    )


with tempfile.TemporaryDirectory() as temp_dir:
    root = Path(temp_dir)
    project = root / "board.epro2"
    other_project = root / "other.epro2"
    project.write_bytes(b"board")
    other_project.write_bytes(b"other")
    lock_root = root / "locks"

    assert (
        MODULE.project_lock_path(project, lock_root)
        != MODULE.project_lock_path(other_project, lock_root)
    )

    with MODULE.ProjectLock(
        project,
        lock_root,
        mode="exclusive",
        owner="parent",
    ) as lock:
        metadata = json.loads(
            lock.path.read_text(encoding="utf-8")
        )
        assert metadata["owner"] == "parent"
        assert metadata["pid"] == os.getpid()
        assert metadata["project"] == str(project.resolve())
        assert metadata["mode"] == "exclusive"

        blocked = subprocess.run(
            [
                sys.executable,
                "-c",
                child_script(
                    project,
                    lock_root,
                    "exclusive",
                    0.25,
                ),
            ],
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        assert blocked.returncode == 0
        assert "timeout" in blocked.stdout

        shared = subprocess.run(
            [
                sys.executable,
                "-c",
                child_script(
                    project,
                    lock_root,
                    "shared",
                    0.25,
                ),
            ],
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        assert shared.returncode == 0
        assert "timeout" in shared.stdout

    acquired = subprocess.run(
        [
            sys.executable,
            "-c",
            child_script(
                project,
                lock_root,
                "exclusive",
                0.25,
            ),
        ],
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert acquired.returncode == 0
    assert "acquired" in acquired.stdout

    with MODULE.ProjectLock(
        project,
        lock_root,
        mode="shared",
        owner="shared-parent",
    ):
        shared_child = subprocess.run(
            [
                sys.executable,
                "-c",
                child_script(
                    project,
                    lock_root,
                    "shared",
                    0.25,
                ),
            ],
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        assert shared_child.returncode == 0
        assert "acquired" in shared_child.stdout

assert MODULE.lock_digest("abc") == "e71fa2190541574b"
assert len(MODULE.project_lock_key("/tmp/sample.epro2")) == 16

with tempfile.TemporaryDirectory() as temp_dir:
    root = Path(temp_dir)
    eprj3 = root / "board.eprj3"
    eprj3.write_text("{}", encoding="utf-8")
    assert MODULE.normalize_project(str(eprj3)) == str(root.resolve())
    os.environ["EDA_FIXER_LOCK_ROOT"] = str(root / "custom-locks")
    try:
        assert MODULE.default_lock_root() == (root / "custom-locks").resolve()
    finally:
        os.environ.pop("EDA_FIXER_LOCK_ROOT", None)

print("project lock contract tests passed")
