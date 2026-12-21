#!/usr/bin/env python3
import importlib.util
import tempfile
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
scripts = root / "scripts"
import sys
if str(scripts) not in sys.path:
    sys.path.insert(0, str(scripts))

import app_update


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


manager_module = load_module(
    "eda_fixer_update_manager",
    scripts / "update_manager.py",
)


def make_manifest(directory):
    dist = directory / "dist"
    dist.mkdir()
    (dist / "EDA-AI-Fixer-Setup.exe").write_bytes(b"setup-binary")
    (dist / "EDA-AI-Fixer-portable.zip").write_bytes(b"portable-binary")
    return app_update.build_release_manifest(
        dist,
        "0.3.0",
        minimum_version="0.2.0",
    )


def make_check_result(manifest, *, automatic=True, available=True):
    return {
        "schemaVersion": app_update.UPDATE_SCHEMA_VERSION,
        "currentVersion": "0.2.0",
        "latestVersion": manifest["version"],
        "updateAvailable": available,
        "manualRequired": not automatic and available,
        "automaticAllowed": automatic and available,
        "manifest": manifest,
    }


def wait_phase(manager, expected, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        snapshot = manager.status()
        if snapshot["phase"] in expected:
            return snapshot
        time.sleep(0.01)
    raise AssertionError(
        f"timed out waiting for {expected}, got {manager.status()}"
    )


with tempfile.TemporaryDirectory() as temporary:
    directory = Path(temporary)
    manifest = make_manifest(directory)
    app_root = directory / "app"
    app_root.mkdir()
    (app_root / "VERSION").write_text("0.2.0\n", encoding="utf-8")
    (app_root / "install-mode.txt").write_text(
        "installed\n",
        encoding="utf-8",
    )

    check_result = make_check_result(manifest)
    staged_calls = []

    def check_fn(current):
        assert current == "0.2.0"
        return check_result

    def stage_fn(root_path, result, layout, progress=None):
        staged_calls.append((Path(root_path), layout))
        staged_file = directory / "staged" / "EDA-AI-Fixer-Setup.exe"
        staged_file.parent.mkdir(parents=True, exist_ok=True)
        staged_file.write_bytes(b"setup-binary")
        if progress:
            progress(7, 13)
            progress(13, 13)
        return {
            "schemaVersion": app_update.UPDATE_SCHEMA_VERSION,
            "version": result["latestVersion"],
            "layout": layout,
            "assetKey": "setup",
            "assetFile": "EDA-AI-Fixer-Setup.exe",
            "path": str(staged_file),
            "sha256": manifest["assets"]["setup"]["sha256"],
            "size": 13,
        }

    manager = manager_module.StudioUpdateManager(
        app_root,
        check_fn=check_fn,
        stage_fn=stage_fn,
        auto_download=True,
    )
    manager.status(trigger_check=True)
    ready = wait_phase(manager, {"ready"})
    assert ready["updateAvailable"] is True
    assert ready["staged"]["version"] == "0.3.0"
    assert ready["progress"]["percent"] == 100
    assert staged_calls == [(app_root, "installed")]

    no_update = make_check_result(
        manifest,
        automatic=False,
        available=False,
    )
    no_update_manager = manager_module.StudioUpdateManager(
        app_root,
        check_fn=lambda current: no_update,
        stage_fn=stage_fn,
        auto_download=True,
    )
    no_update_manager.status(trigger_check=True)
    idle = wait_phase(no_update_manager, {"idle"})
    assert idle["updateAvailable"] is False

    manual = make_check_result(manifest, automatic=False)
    manual_manager = manager_module.StudioUpdateManager(
        app_root,
        check_fn=lambda current: manual,
        stage_fn=stage_fn,
        auto_download=True,
    )
    manual_manager.status(trigger_check=True)
    manual_state = wait_phase(manual_manager, {"manual_required"})
    assert manual_state["automaticAllowed"] is False
    assert manual_state["staged"] is None

    def failing_check(current):
        raise RuntimeError("HTTP 503 from remote")

    failed_manager = manager_module.StudioUpdateManager(
        app_root,
        check_fn=failing_check,
        stage_fn=stage_fn,
        auto_download=True,
    )
    failed_manager.status(trigger_check=True)
    failed_state = wait_phase(failed_manager, {"check_error"})
    assert "无法连接更新服务" in failed_state["error"]
    assert "503" not in failed_state["error"]

print("update manager tests passed")
