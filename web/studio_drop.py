#!/usr/bin/env python3
from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import unquote, urlparse


WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEB_DIR.parent

WINDOWS_DRIVE_RE = re.compile(r"^([A-Za-z]):[\\/](.*)$")
WSL_UNC_PREFIXES = ("\\\\wsl.localhost\\", "\\\\wsl$\\")
STUDIO_DROP_FILE_SUFFIXES = frozenset({".eprj3", ".epro2"})
STUDIO_DROP_MAX_DEPTH = 6
STUDIO_DROP_MAX_ENTRIES = 50000
STUDIO_DROP_SKIPPED_DIRS = frozenset({
    ".git",
    ".cache",
    ".venv",
    "__pycache__",
    "_deps",
    "cmakefiles",
    "node_modules",
    "venv",
})


def normalize_project_path(value):
    text = str(value or "").strip()
    while (
        len(text) >= 2
        and text[0] == text[-1]
        and text[0] in {'"', "'"}
    ):
        text = text[1:-1].strip()

    if text.lower().startswith("file://"):
        parsed = urlparse(text)
        text = unquote(parsed.path or "")
        if re.match(r"^/[A-Za-z]:/", text):
            text = text[1:]

    drive_match = WINDOWS_DRIVE_RE.match(text)
    if drive_match:
        if os.name == "nt":
            return text
        drive = drive_match.group(1).lower()
        relative = drive_match.group(2).replace("\\", "/")
        return f"/mnt/{drive}/{relative}"

    if os.name == "nt":
        mnt_match = re.match(r"^/mnt/([A-Za-z])/(.*)$", text)
        if mnt_match:
            drive = mnt_match.group(1).upper()
            relative = mnt_match.group(2).replace("/", "\\")
            return f"{drive}:\\{relative}"
        return text

    lowered = text.lower()
    for prefix in WSL_UNC_PREFIXES:
        if not lowered.startswith(prefix):
            continue
        parts = [part for part in text[2:].split("\\") if part]
        if len(parts) >= 3:
            return "/" + "/".join(parts[2:])

    return text


def normalize_studio_drop_name(value):
    text = str(value or "").strip()
    if (
        not text
        or len(text) > 255
        or "/" in text
        or "\\" in text
        or "\x00" in text
        or text in {".", ".."}
    ):
        raise ValueError("invalid dropped project name")
    return text


def studio_drop_roots():
    candidates = []

    def add(value):
        normalized = normalize_project_path(value)
        if not normalized:
            return
        candidate = Path(normalized).expanduser()
        try:
            if candidate.is_dir():
                candidates.append(candidate.resolve())
        except OSError:
            return

    raw_env = os.environ.get("EDA_STUDIO_DROP_ROOTS", "")
    for item in raw_env.split(os.pathsep):
        add(item)

    add(REPO_ROOT / "build")

    desktop_paths = (
        "Desktop",
        "OneDrive/Desktop",
        "OneDrive/桌面",
        "桌面",
    )

    if os.name == "nt":
        home = Path.home()
        for relative in desktop_paths:
            add(home / relative)

        onedrive = os.environ.get("OneDrive", "").strip()
        if onedrive:
            for relative in ("Desktop", "桌面"):
                add(Path(onedrive) / relative)
    else:
        windows_users = Path("/mnt/c/Users")
        try:
            user_dirs = sorted(
                windows_users.iterdir(),
                key=lambda item: item.name.lower(),
            )
        except OSError:
            user_dirs = []

        ignored_users = {
            "all users",
            "default",
            "default user",
            "public",
        }
        for user_dir in user_dirs:
            if user_dir.name.lower() in ignored_users:
                continue
            for relative in desktop_paths:
                add(user_dir / relative)

    roots = []
    seen = set()
    for root in candidates:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        roots.append(root)
    return tuple(roots)


def _is_complete_eprj3_index(index):
    if not index.is_file():
        return False
    parent = index.parent
    return any(
        (parent / name).is_dir()
        for name in ("pcb", "sch")
    )


def _drop_index_for_directory(directory):
    preferred = directory / f"{directory.name}.eprj3"
    if preferred.is_file():
        return preferred
    try:
        matches = sorted(
            item
            for item in directory.iterdir()
            if item.is_file() and item.suffix.lower() == ".eprj3"
        )
    except OSError:
        return None
    return matches[0] if len(matches) == 1 else None


def resolve_studio_drop_project(
    name,
    size=None,
    kind="file",
    roots=None,
):
    normalized_name = normalize_studio_drop_name(name)
    normalized_kind = str(kind or "file").strip().lower()
    if normalized_kind not in {"file", "directory"}:
        raise ValueError("unsupported dropped project kind")

    suffix = Path(normalized_name).suffix.lower()
    if (
        normalized_kind == "file"
        and suffix not in STUDIO_DROP_FILE_SUFFIXES
    ):
        return []

    expected_size = None
    if size is not None and size != "":
        try:
            expected_size = int(size)
        except (TypeError, ValueError) as error:
            raise ValueError("invalid dropped file size") from error
        if expected_size < 0:
            raise ValueError("invalid dropped file size")

    scan_roots = (
        studio_drop_roots()
        if roots is None
        else tuple(roots)
    )
    found = []
    seen = set()
    visited = 0

    for raw_root in scan_roots:
        try:
            root = Path(str(raw_root)).expanduser().resolve()
        except OSError:
            continue
        if not root.is_dir():
            continue

        for current_text, dirnames, filenames in os.walk(
            root,
            topdown=True,
            followlinks=False,
        ):
            current = Path(current_text)
            child_dirs = sorted(
                item
                for item in dirnames
                if item.lower() not in STUDIO_DROP_SKIPPED_DIRS
                and not item.startswith(".")
            )
            visited += 1 + len(filenames) + len(child_dirs)
            if visited > STUDIO_DROP_MAX_ENTRIES:
                raise RuntimeError(
                    "too many files while resolving dropped project"
                )

            relative_depth = len(current.relative_to(root).parts)
            if relative_depth >= STUDIO_DROP_MAX_DEPTH:
                child_dirs = []

            if normalized_kind == "directory":
                directories = [current]
                directories.extend(
                    current / child for child in child_dirs
                )
                for directory in directories:
                    if directory.name != normalized_name:
                        continue
                    index = _drop_index_for_directory(directory)
                    if (
                        index is None
                        or not _is_complete_eprj3_index(index)
                    ):
                        continue
                    try:
                        resolved = index.resolve()
                    except OSError:
                        continue
                    key = str(resolved)
                    if key not in seen:
                        seen.add(key)
                        found.append(key)
            elif normalized_name in filenames:
                candidate = current / normalized_name
                try:
                    if (
                        expected_size is not None
                        and candidate.stat().st_size != expected_size
                    ):
                        continue
                    resolved = candidate.resolve()
                except OSError:
                    continue
                if (
                    resolved.suffix.lower() == ".eprj3"
                    and not _is_complete_eprj3_index(resolved)
                ):
                    continue
                key = str(resolved)
                if key not in seen:
                    seen.add(key)
                    found.append(key)

            dirnames[:] = child_dirs

    return sorted(found)
