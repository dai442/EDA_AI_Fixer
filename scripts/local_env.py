#!/usr/bin/env python3
"""Safely load local KEY=VALUE assignments without shell evaluation."""

from __future__ import annotations

from collections.abc import MutableMapping
import os
from pathlib import Path
import re

MAX_ENV_FILE_BYTES = 1024 * 1024
MAX_ENV_VALUE_CHARS = 64 * 1024

_ASSIGNMENT_RE = re.compile(
    r"^(?:export[ \t]+)?"
    r"(?P<key>[A-Za-z_][A-Za-z0-9_]*)[ \t]*="
    r"[ \t]*(?P<value>.*)$"
)

_FORBIDDEN_KEYS = frozenset(
    {
        "APPDATA",
        "BASH_ENV",
        "BASHOPTS",
        "CDPATH",
        "COMSPEC",
        "CURL_CA_BUNDLE",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "ENV",
        "GLOBIGNORE",
        "HOME",
        "IFS",
        "JAVA_TOOL_OPTIONS",
        "LD_LIBRARY_PATH",
        "LD_PRELOAD",
        "LOCALAPPDATA",
        "NODE_OPTIONS",
        "NODE_PATH",
        "PATHEXT",
        "PATH",
        "PERL5OPT",
        "PYTHONHOME",
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "REQUESTS_CA_BUNDLE",
        "RUBYOPT",
        "SHELLOPTS",
        "SSL_CERT_DIR",
        "SSL_CERT_FILE",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "USERPROFILE",
        "WINDIR",
        "_JAVA_OPTIONS",
    }
)


def _parse_env_value(raw: str) -> str | None:
    """Parse one literal shell-style value without any expansion."""
    text = raw.strip()
    if not text or text.startswith("#"):
        return ""

    output: list[str] = []
    index = 0
    quote = ""
    word_started = False

    while index < len(text):
        char = text[index]

        if quote == "'":
            if char == "'":
                quote = ""
                word_started = True
                index += 1
            else:
                output.append(char)
                index += 1
            continue

        if quote == '"':
            if char == '"':
                quote = ""
                word_started = True
                index += 1
                continue
            if (
                char == "\\"
                and index + 1 < len(text)
                and text[index + 1] in {"\\", '"'}
            ):
                output.append(text[index + 1])
                index += 2
                continue
            output.append(char)
            index += 1
            continue

        if char in {"'", '"'}:
            quote = char
            word_started = True
            index += 1
            continue

        if char == "\\":
            if index + 1 >= len(text):
                return None
            output.append(text[index + 1])
            word_started = True
            index += 2
            continue

        if char.isspace():
            next_index = index
            while (
                next_index < len(text)
                and text[next_index].isspace()
            ):
                next_index += 1
            if next_index >= len(text) or text[next_index] == "#":
                return "".join(output)
            return None

        if char == "#" and not word_started:
            return ""

        output.append(char)
        word_started = True
        index += 1

    if quote:
        return None
    return "".join(output)


def _parse_local_env_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _ASSIGNMENT_RE.match(line.lstrip(" \t"))
        if match is None:
            continue

        key = match.group("key")
        if key.upper() in _FORBIDDEN_KEYS:
            continue

        value = _parse_env_value(match.group("value"))
        if value is None:
            continue
        if len(value) > MAX_ENV_VALUE_CHARS or "\x00" in value:
            continue
        values[key] = value
    return values


def _read_local_env_text(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_ENV_FILE_BYTES + 1)
    except OSError:
        return ""
    if len(raw) > MAX_ENV_FILE_BYTES:
        return ""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return ""


def load_local_env(
    path: str | Path,
    environ: MutableMapping[str, str] | None = None,
    *,
    override: bool = False,
) -> tuple[str, ...]:
    """Load literal KEY=VALUE assignments into an environment mapping."""
    target = os.environ if environ is None else environ
    values = _parse_local_env_text(_read_local_env_text(Path(path)))
    loaded: list[str] = []

    for key, value in values.items():
        if key.upper() in _FORBIDDEN_KEYS:
            continue
        if not override and key in target:
            continue
        target[key] = value
        loaded.append(key)

    return tuple(loaded)
