#!/usr/bin/env python3
"""Background update state manager for Studio."""

from __future__ import annotations

import copy
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import app_update


DEFAULT_CHECK_INTERVAL_SECONDS = 6 * 60 * 60


def _localized_update_error(error: Exception) -> str:
    text = str(error or "").lower()
    if "not allowed" in text or "minimum" in text:
        return "当前版本需要手动下载安装。"
    if (
        "https" in text
        or "host" in text
        or "url" in text
        or "repository" in text
    ):
        return "更新来源未通过安全校验。"
    if "manifest" in text or "schema" in text or "json" in text:
        return "更新清单格式无效。"
    if (
        "sha256" in text
        or "size" in text
        or "download" in text
    ):
        return "更新包下载或完整性校验失败。"
    return "无法连接更新服务，请检查网络后重试。"


class StudioUpdateManager:
    def __init__(
        self,
        root: str | Path,
        *,
        check_fn: Callable[[str], dict[str, Any]] | None = None,
        stage_fn: Callable[..., dict[str, Any]] | None = None,
        version_reader: Callable[[str | Path], str] | None = None,
        layout_detector: Callable[[str | Path], str] | None = None,
        auto_download: bool = True,
        check_interval_seconds: float = DEFAULT_CHECK_INTERVAL_SECONDS,
    ) -> None:
        self.root = Path(root)
        self._check_fn = check_fn or app_update.check_for_update
        self._stage_fn = stage_fn or app_update.stage_update
        self._version_reader = (
            version_reader or app_update.read_current_version
        )
        self._layout_detector = (
            layout_detector or app_update.detect_install_layout
        )
        self._auto_download = bool(auto_download)
        self._check_interval_seconds = max(
            0.0, float(check_interval_seconds)
        )
        self._lock = threading.RLock()
        self._check_thread: threading.Thread | None = None
        self._download_thread: threading.Thread | None = None
        self._check_generation = 0
        self._download_generation = 0
        self._check_result: dict[str, Any] | None = None
        self._state: dict[str, Any] = {
            "schemaVersion": "eda-update-status-v1",
            "phase": "idle",
            "currentVersion": "0.0.0",
            "latestVersion": "",
            "updateAvailable": False,
            "manualRequired": False,
            "automaticAllowed": False,
            "layout": "portable",
            "manifest": None,
            "staged": None,
            "progress": {
                "downloaded": 0,
                "total": 0,
                "percent": 0,
            },
            "error": "",
            "lastCheckedAt": 0.0,
        }
        self._refresh_static_state()

    def _refresh_static_state(self) -> None:
        with self._lock:
            try:
                self._state["currentVersion"] = (
                    self._version_reader(self.root)
                )
            except Exception:
                pass
            try:
                self._state["layout"] = (
                    self._layout_detector(self.root)
                )
            except Exception:
                pass

    def _thread_alive(
        self,
        thread: threading.Thread | None,
    ) -> bool:
        return bool(thread and thread.is_alive())

    def _snapshot_locked(self) -> dict[str, Any]:
        return copy.deepcopy(self._state)

    def status(self, *, trigger_check: bool = False) -> dict[str, Any]:
        if trigger_check:
            return self.start_check(force=False)
        with self._lock:
            return self._snapshot_locked()

    def mark_installing(self) -> dict[str, Any]:
        with self._lock:
            if self._state["phase"] != "ready":
                raise RuntimeError(
                    "no verified update is ready to install"
                )
            self._state["phase"] = "installing"
            self._state["error"] = ""
            return self._snapshot_locked()

    def mark_install_failed(self, message: str) -> dict[str, Any]:
        with self._lock:
            self._state["phase"] = "ready"
            self._state["error"] = str(message or "")
            return self._snapshot_locked()

    def start_check(self, *, force: bool = False) -> dict[str, Any]:
        with self._lock:
            last_checked = float(
                self._state.get("lastCheckedAt") or 0.0
            )
            if (
                not force
                and last_checked > 0.0
                and time.time() - last_checked
                < self._check_interval_seconds
            ):
                return self._snapshot_locked()
            if self._thread_alive(self._check_thread):
                return self._snapshot_locked()
            if self._thread_alive(self._download_thread):
                return self._snapshot_locked()
            if (
                not force
                and self._check_result is not None
                and self._state["phase"]
                not in {"idle", "check_error", "download_error"}
            ):
                return self._snapshot_locked()

            self._check_generation += 1
            generation = self._check_generation
            self._state.update(
                {
                    "phase": "checking",
                    "error": "",
                    "staged": None,
                    "latestVersion": "",
                    "updateAvailable": False,
                    "manualRequired": False,
                    "automaticAllowed": False,
                    "manifest": None,
                    "progress": {
                        "downloaded": 0,
                        "total": 0,
                        "percent": 0,
                    },
                }
            )
            thread = threading.Thread(
                target=self._run_check,
                args=(generation,),
                name="eda-update-check",
                daemon=True,
            )
            self._check_thread = thread
            thread.start()
            return self._snapshot_locked()

    def _run_check(self, generation: int) -> None:
        try:
            current = self._version_reader(self.root)
            result = self._check_fn(current)
        except Exception as error:
            with self._lock:
                if generation != self._check_generation:
                    return
                self._state["phase"] = "check_error"
                self._state["error"] = _localized_update_error(error)
                self._state["lastCheckedAt"] = time.time()
            return

        should_download = False
        with self._lock:
            if generation != self._check_generation:
                return
            self._check_result = result
            manifest = result.get("manifest")
            update_available = bool(result.get("updateAvailable"))
            manual_required = bool(result.get("manualRequired"))
            automatic_allowed = bool(result.get("automaticAllowed"))
            self._state.update(
                {
                    "currentVersion": str(
                        result.get("currentVersion") or current
                    ),
                    "latestVersion": str(
                        result.get("latestVersion") or ""
                    ),
                    "updateAvailable": update_available,
                    "manualRequired": manual_required,
                    "automaticAllowed": automatic_allowed,
                    "manifest": copy.deepcopy(manifest),
                    "staged": None,
                    "progress": {
                        "downloaded": 0,
                        "total": 0,
                        "percent": 0,
                    },
                    "error": "",
                    "lastCheckedAt": time.time(),
                }
            )
            if not update_available:
                self._state["phase"] = "idle"
            elif manual_required or not automatic_allowed:
                self._state["phase"] = "manual_required"
            else:
                self._state["phase"] = "available"
                should_download = self._auto_download

        if should_download:
            self.start_download()

    def start_download(self) -> dict[str, Any]:
        with self._lock:
            if self._thread_alive(self._download_thread):
                return self._snapshot_locked()
            result = self._check_result
            if not result or not result.get("automaticAllowed"):
                if self._state["phase"] != "manual_required":
                    self._state["phase"] = "download_error"
                    self._state["error"] = (
                        "当前没有可自动下载的更新。"
                    )
                return self._snapshot_locked()
            if self._state["phase"] == "ready":
                return self._snapshot_locked()

            self._download_generation += 1
            generation = self._download_generation
            self._state.update(
                {
                    "phase": "downloading",
                    "error": "",
                    "staged": None,
                    "progress": {
                        "downloaded": 0,
                        "total": 0,
                        "percent": 0,
                    },
                }
            )
            thread = threading.Thread(
                target=self._run_download,
                args=(generation, result),
                name="eda-update-download",
                daemon=True,
            )
            self._download_thread = thread
            thread.start()
            return self._snapshot_locked()

    def _run_download(
        self,
        generation: int,
        check_result: dict[str, Any],
    ) -> None:
        layout = self._layout_detector(self.root)

        def progress(downloaded: int, total: int) -> None:
            percent = 0
            if total > 0:
                percent = min(
                    100,
                    max(0, int(downloaded * 100 / total)),
                )
            with self._lock:
                if generation != self._download_generation:
                    return
                self._state["progress"] = {
                    "downloaded": int(downloaded),
                    "total": int(total),
                    "percent": percent,
                }

        try:
            staged = self._stage_fn(
                self.root,
                check_result,
                layout,
                progress=progress,
            )
        except Exception as error:
            with self._lock:
                if generation != self._download_generation:
                    return
                self._state["phase"] = "download_error"
                self._state["error"] = _localized_update_error(error)
            return

        with self._lock:
            if generation != self._download_generation:
                return
            self._state["phase"] = "ready"
            self._state["staged"] = copy.deepcopy(staged)
            self._state["layout"] = layout
            self._state["error"] = ""
            progress_data = self._state.get("progress") or {}
            total = int(progress_data.get("total") or 0)
            self._state["progress"] = {
                "downloaded": total,
                "total": total,
                "percent": 100 if total else 0,
            }
