#!/usr/bin/env python3
import hashlib
import importlib.util
import tempfile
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


installer = load_module(
    "eda_fixer_update_installer",
    scripts / "update_installer.py",
)

with tempfile.TemporaryDirectory() as temporary:
    directory = Path(temporary)
    local_app_data = directory / "local"
    environment = {"LOCALAPPDATA": str(local_app_data)}
    app_root = directory / "EDA-AI-Fixer"
    app_root.mkdir()
    (app_root / "EDA-AI-Fixer.exe").write_bytes(b"launcher")
    (app_root / "install-mode.txt").write_text(
        "installed\n",
        encoding="utf-8",
    )

    cache_root = (
        local_app_data
        / "EDA_AI_Fixer"
        / "updates"
        / "0.3.0"
    )
    cache_root.mkdir(parents=True)
    asset = cache_root / "EDA-AI-Fixer-Setup.exe"
    asset.write_bytes(b"setup-binary")
    digest = hashlib.sha256(b"setup-binary").hexdigest()
    staged = {
        "schemaVersion": app_update.UPDATE_SCHEMA_VERSION,
        "version": "0.3.0",
        "layout": "installed",
        "assetKey": "setup",
        "assetFile": "EDA-AI-Fixer-Setup.exe",
        "path": str(asset),
        "sha256": digest,
        "size": 12,
    }

    validated = installer.validate_staged_update(
        app_root,
        staged,
        environ=environment,
    )
    assert validated["assetPath"] == asset.resolve()
    assert validated["launcher"].name == "EDA-AI-Fixer.exe"

    captured = {}

    class FakeProcess:
        pid = 4321

    def fake_popen(args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return FakeProcess()

    launched = installer.launch_staged_update(
        app_root,
        staged,
        popen=fake_popen,
        platform_name="nt",
        wait_pids=[111, 222],
        environ=environment,
    )
    assert launched["pid"] == 4321
    assert "--apply-update" in captured["args"]
    assert "--layout" in captured["args"]
    assert "installed" in captured["args"]
    assert "--wait-pid" in captured["args"]
    assert "111" in captured["args"]
    assert "222" in captured["args"]
    assert captured["kwargs"]["creationflags"] == 0x08000000
    assert captured["kwargs"]["cwd"] == str(app_root.resolve())

    try:
        installer.launch_staged_update(
            app_root,
            staged,
            popen=fake_popen,
            platform_name="posix",
            environ=environment,
        )
    except installer.UpdateInstallError:
        pass
    else:
        raise AssertionError("non-Windows launch was accepted")

    outside = directory / "outside.exe"
    outside.write_bytes(b"setup-binary")
    bad = dict(staged)
    bad["path"] = str(outside)
    try:
        installer.validate_staged_update(
            app_root,
            bad,
            environ=environment,
        )
    except installer.UpdateInstallError:
        pass
    else:
        raise AssertionError("outside update path was accepted")

    tampered = dict(staged)
    tampered["sha256"] = "0" * 64
    try:
        installer.validate_staged_update(
            app_root,
            tampered,
            environ=environment,
        )
    except installer.UpdateInstallError:
        pass
    else:
        raise AssertionError("SHA256 mismatch was accepted")

print("update installer tests passed")
