#!/usr/bin/env python3
from __future__ import annotations

import getpass
import os
import signal
import subprocess
from typing import Any


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _PROCESS_SYNCHRONIZE = 0x00100000
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x00001000
    _WAIT_OBJECT_0 = 0x00000000
    _WAIT_TIMEOUT = 0x00000102
    _ERROR_ACCESS_DENIED = 5
    _STILL_ACTIVE = 259

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.argtypes = [
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.DWORD,
    ]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.WaitForSingleObject.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.GetExitCodeProcess.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL


def process_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False

    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    access = _PROCESS_SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION
    handle = _kernel32.OpenProcess(access, False, pid)
    if not handle:
        error = ctypes.get_last_error()
        return error == _ERROR_ACCESS_DENIED

    try:
        waited = _kernel32.WaitForSingleObject(handle, 0)
        if waited == _WAIT_TIMEOUT:
            return True
        if waited == _WAIT_OBJECT_0:
            return False

        exit_code = wintypes.DWORD()
        if _kernel32.GetExitCodeProcess(
            handle,
            ctypes.byref(exit_code),
        ):
            return exit_code.value == _STILL_ACTIVE
        return False
    finally:
        _kernel32.CloseHandle(handle)


def popen_group_kwargs(hide_window: bool = False) -> dict[str, Any]:
    if os.name == "nt":
        flags = getattr(
            subprocess,
            "CREATE_NEW_PROCESS_GROUP",
            0,
        )
        if hide_window:
            flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return {"creationflags": flags}
    return {"start_new_session": True}


def _taskkill(pid: int, force: bool) -> None:
    command = ["taskkill", "/PID", str(pid), "/T"]
    if force:
        command.append("/F")

    kwargs: dict[str, Any] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "check": False,
    }
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if no_window:
        kwargs["creationflags"] = no_window

    try:
        subprocess.run(command, **kwargs)
    except OSError:
        pass


def _signal_process_group(process: subprocess.Popen[Any], force: bool) -> None:
    signal_number = signal.SIGKILL if force else signal.SIGTERM
    try:
        os.killpg(os.getpgid(process.pid), signal_number)
        return
    except (ProcessLookupError, PermissionError, OSError):
        pass

    try:
        if force:
            process.kill()
        else:
            process.terminate()
    except OSError:
        pass


def terminate_process_tree(
    process: subprocess.Popen[Any],
    grace_seconds: float = 5.0,
) -> None:
    if process.poll() is not None:
        return

    if os.name == "nt":
        _taskkill(process.pid, force=False)
    else:
        _signal_process_group(process, force=False)

    try:
        process.wait(timeout=max(0.0, float(grace_seconds)))
        return
    except subprocess.TimeoutExpired:
        pass

    if os.name == "nt":
        _taskkill(process.pid, force=True)
    else:
        _signal_process_group(process, force=True)

    try:
        process.wait(timeout=5.0)
        return
    except subprocess.TimeoutExpired:
        pass

    try:
        process.kill()
    except OSError:
        pass
    process.wait()


def restrict_file_to_current_user(path: str | Path) -> None:
    target = str(path)

    if os.name != "nt":
        os.chmod(target, 0o600)
        return

    username = os.environ.get("USERNAME") or getpass.getuser()
    if not username:
        raise OSError("unable to determine current Windows user")

    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        [
            "icacls",
            target,
            "/inheritance:r",
            "/grant:r",
            f"{username}:F",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=no_window,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise OSError(
            f"icacls failed for {target}: {detail or result.returncode}"
        )
