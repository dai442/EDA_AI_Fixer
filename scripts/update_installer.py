#!/usr/bin/env python3
"""Start a verified staged update through the native Windows launcher."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, MutableMapping

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import app_update

_WINDOWS_CREATE_NO_WINDOW = 0x08000000


class UpdateInstallError(RuntimeError):
    pass


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(256 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def validate_staged_update(
    root: str | Path,
    staged: Any,
    *,
    environ: MutableMapping[str, str] | None = None,
) -> dict[str, Any]:
    if not isinstance(staged, dict):
        raise UpdateInstallError("更新暂存信息无效。")

    layout = str(staged.get("layout") or "").strip()
    asset_key = {
        "installed": "setup",
        "portable": "portable",
    }.get(layout)
    expected_file = (
        app_update.MANIFEST_ASSET_FILES.get(asset_key)
        if asset_key is not None
        else None
    )
    if expected_file is None:
        raise UpdateInstallError("不支持的更新安装类型。")

    version = app_update.normalize_version(
        str(staged.get("version") or "")
    )
    asset_file = str(staged.get("assetFile") or "").strip()
    if asset_file != expected_file:
        raise UpdateInstallError("更新包文件名不符合要求。")

    asset_path = Path(str(staged.get("path") or "")).resolve()
    updates_root = app_update.update_cache_root(
        root,
        environ,
    ).resolve()
    try:
        asset_path.relative_to(updates_root)
    except ValueError as error:
        raise UpdateInstallError("更新包不在受信任的更新目录中。") from error

    if not asset_path.is_file():
        raise UpdateInstallError("更新包文件不存在。")

    expected_size = staged.get("size")
    expected_digest = str(staged.get("sha256") or "").lower()
    if (
        isinstance(expected_size, bool)
        or not isinstance(expected_size, int)
        or expected_size <= 0
        or len(expected_digest) != 64
    ):
        raise UpdateInstallError("更新包校验信息无效。")
    if asset_path.stat().st_size != expected_size:
        raise UpdateInstallError("更新包大小校验失败。")
    if _sha256_file(asset_path) != expected_digest:
        raise UpdateInstallError("更新包 SHA256 校验失败。")

    app_root = Path(root).resolve()
    launcher = app_root / "EDA-AI-Fixer.exe"
    if not launcher.is_file():
        raise UpdateInstallError(
            "未找到 Windows 启动器，请使用安装版或完整解压的便携版。"
        )

    return {
        "root": app_root,
        "launcher": launcher,
        "assetPath": asset_path,
        "assetFile": asset_file,
        "version": version,
        "layout": layout,
        "size": expected_size,
        "sha256": expected_digest,
    }


def launch_staged_update(
    root: str | Path,
    staged: Any,
    *,
    popen: Callable[..., Any] | None = None,
    platform_name: str | None = None,
    wait_pids: list[int] | None = None,
    environ: MutableMapping[str, str] | None = None,
) -> dict[str, Any]:
    current_platform = os.name if platform_name is None else platform_name
    if current_platform != "nt":
        raise UpdateInstallError("自动安装仅支持 Windows 打包版本。")

    validated = validate_staged_update(
        root,
        staged,
        environ=environ,
    )
    pids = (
        list(wait_pids)
        if wait_pids is not None
        else [os.getpid(), os.getppid()]
    )
    wait_pid = int(pids[0]) if pids else 0
    wait_parent_pid = int(pids[1]) if len(pids) > 1 else 0

    args = [
        str(validated["launcher"]),
        "--apply-update",
        "--root",
        str(validated["root"]),
        "--asset",
        str(validated["assetPath"]),
        "--version",
        validated["version"],
        "--layout",
        validated["layout"],
        "--size",
        str(validated["size"]),
        "--sha256",
        validated["sha256"],
        "--wait-pid",
        str(wait_pid),
        "--wait-parent-pid",
        str(wait_parent_pid),
    ]

    runner = subprocess.Popen if popen is None else popen
    try:
        process = runner(
            args,
            cwd=str(validated["root"]),
            creationflags=_WINDOWS_CREATE_NO_WINDOW,
            close_fds=True,
        )
    except OSError as error:
        raise UpdateInstallError("无法启动更新安装程序。") from error

    wait_method = getattr(process, "wait", None)
    if callable(wait_method):
        try:
            exit_code = wait_method(timeout=30)
        except Exception as error:
            kill_method = getattr(process, "kill", None)
            if callable(kill_method):
                kill_method()
            raise UpdateInstallError(
                "更新启动器没有在限定时间内完成准备。"
            ) from error
        if exit_code not in (None, 0):
            raise UpdateInstallError("无法准备更新安装程序。")

    return {
        "pid": int(getattr(process, "pid", 0) or 0),
        "launcher": str(validated["launcher"]),
        "assetPath": str(validated["assetPath"]),
        "version": validated["version"],
        "layout": validated["layout"],
        "args": args,
    }
