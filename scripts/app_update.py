#!/usr/bin/env python3
"""Safe application update checks, manifest validation, and asset staging."""

from __future__ import annotations

from collections.abc import Callable, MutableMapping
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from urllib.parse import urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    Request,
    build_opener,
)

UPDATE_SCHEMA_VERSION = "eda-app-update-v1"
GITHUB_OWNER = "dai442"
GITHUB_REPO = "EDA_AI_Fixer"
UPDATE_MANIFEST_URL = (
    f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/"
    "releases/latest/download/latest.json"
)

MANIFEST_ASSET_FILES = {
    "setup": "EDA-AI-Fixer-Setup.exe",
    "portable": "EDA-AI-Fixer-portable.zip",
}
ALLOWED_RELEASE_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
    }
)

MAX_MANIFEST_BYTES = 256 * 1024
MAX_ASSET_BYTES = 512 * 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 256 * 1024

_VERSION_RE = re.compile(
    r"^v?(?P<major>0|[1-9][0-9]*)"
    r"\.(?P<minor>0|[1-9][0-9]*)"
    r"\.(?P<patch>0|[1-9][0-9]*)"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z.-]+)?$"
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_TAG_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class UpdateError(RuntimeError):
    pass


def normalize_version(value: str) -> str:
    text = str(value or "").strip()
    match = _VERSION_RE.fullmatch(text)
    if match is None:
        raise UpdateError(f"invalid semantic version: {value!r}")
    prerelease = match.group("pre")
    suffix = f"-{prerelease}" if prerelease else ""
    return (
        f"{int(match.group('major'))}."
        f"{int(match.group('minor'))}."
        f"{int(match.group('patch'))}{suffix}"
    )


def _version_key(value: str) -> tuple[Any, ...]:
    normalized = normalize_version(value)
    match = _VERSION_RE.fullmatch(normalized)
    if match is None:
        raise UpdateError(f"invalid semantic version: {value!r}")
    prerelease = match.group("pre")
    if prerelease:
        segments = []
        for part in prerelease.split("."):
            if part.isdigit():
                segments.append((0, int(part)))
            else:
                segments.append((1, part))
        pre_flag = 0
        pre_key = tuple(segments)
    else:
        pre_flag = 1
        pre_key = ()
    return (
        int(match.group("major")),
        int(match.group("minor")),
        int(match.group("patch")),
        pre_flag,
        pre_key,
    )


def compare_versions(left: str, right: str) -> int:
    left_key = _version_key(left)
    right_key = _version_key(right)
    if left_key < right_key:
        return -1
    if left_key > right_key:
        return 1
    return 0


def _validate_update_url(
    url: str,
    *,
    require_release_path: bool,
) -> str:
    text = str(url or "").strip()
    if not text:
        raise UpdateError("update URL is empty")
    parsed = urlsplit(text)
    if parsed.scheme.lower() != "https":
        raise UpdateError("update URL must use HTTPS")
    if parsed.username or parsed.password:
        raise UpdateError("update URL must not contain credentials")
    try:
        port = parsed.port
    except ValueError as error:
        raise UpdateError("update URL has an invalid port") from error
    if port not in (None, 443):
        raise UpdateError("update URL must use the standard HTTPS port")

    hostname = (parsed.hostname or "").lower()
    if hostname not in ALLOWED_RELEASE_HOSTS:
        raise UpdateError(f"update host is not allowed: {hostname or '(empty)'}")

    if require_release_path:
        prefix = (
            f"/{GITHUB_OWNER}/{GITHUB_REPO}/releases/"
        ).lower()
        if not parsed.path.lower().startswith(prefix):
            raise UpdateError("update URL is outside the release repository")
        if parsed.query or parsed.fragment:
            raise UpdateError(
                "release asset URL must not contain query or fragment"
            )
        if any(
            segment == ".."
            for segment in parsed.path.split("/")
        ):
            raise UpdateError("release asset URL contains path traversal")
    return text


class _SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(
        self,
        req,
        fp,
        code,
        msg,
        headers,
        newurl,
    ):
        _validate_update_url(newurl, require_release_path=False)
        return super().redirect_request(
            req,
            fp,
            code,
            msg,
            headers,
            newurl,
        )


def _default_open_url(url: str, timeout: float):
    request = Request(
        url,
        headers={
            "User-Agent": "EDA-AI-Fixer-Updater/1",
            "Accept": "application/json, application/octet-stream",
        },
    )
    opener = build_opener(_SafeRedirectHandler())
    return opener.open(request, timeout=timeout)


def _content_length(headers: Any) -> int | None:
    value = None
    if headers is not None:
        value = headers.get("Content-Length")
    if value is None:
        return None
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def validate_update_manifest(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise UpdateError("update manifest must be a JSON object")
    if raw.get("schemaVersion") != UPDATE_SCHEMA_VERSION:
        raise UpdateError("unsupported update manifest schema")

    version = normalize_version(str(raw.get("version") or ""))
    minimum_version = normalize_version(
        str(raw.get("minimumVersion") or "0.0.0")
    )
    if compare_versions(minimum_version, version) > 0:
        raise UpdateError(
            "minimumVersion cannot be newer than version"
        )

    raw_assets = raw.get("assets")
    if not isinstance(raw_assets, dict):
        raise UpdateError("manifest assets must be an object")

    assets: dict[str, dict[str, Any]] = {}
    for asset_key, expected_file in MANIFEST_ASSET_FILES.items():
        item = raw_assets.get(asset_key)
        if not isinstance(item, dict):
            raise UpdateError(f"manifest asset missing: {asset_key}")
        if str(item.get("file") or "") != expected_file:
            raise UpdateError(
                f"unexpected file name for {asset_key}: "
                f"{item.get('file')!r}"
            )
        url = _validate_update_url(
            str(item.get("url") or ""),
            require_release_path=True,
        )
        digest = str(item.get("sha256") or "").strip().lower()
        if _SHA256_RE.fullmatch(digest) is None:
            raise UpdateError(
                f"invalid SHA256 for manifest asset: {asset_key}"
            )
        size = item.get("size")
        if (
            isinstance(size, bool)
            or not isinstance(size, int)
            or size <= 0
            or size > MAX_ASSET_BYTES
        ):
            raise UpdateError(
                f"invalid size for manifest asset: {asset_key}"
            )
        assets[asset_key] = {
            "file": expected_file,
            "url": url,
            "sha256": digest,
            "size": size,
        }

    tag = str(raw.get("tag") or f"v{version}").strip()
    if _TAG_RE.fullmatch(tag) is None:
        raise UpdateError(f"invalid release tag: {tag!r}")

    return {
        "schemaVersion": UPDATE_SCHEMA_VERSION,
        "version": version,
        "minimumVersion": minimum_version,
        "tag": tag,
        "publishedAt": str(raw.get("publishedAt") or "").strip(),
        "notes": str(raw.get("notes") or "").strip(),
        "assets": assets,
    }


def check_for_update(
    current_version: str,
    *,
    manifest_url: str = UPDATE_MANIFEST_URL,
    open_url: Callable[[str, float], Any] | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    current = normalize_version(current_version)
    _validate_update_url(manifest_url, require_release_path=True)
    fetch = _default_open_url if open_url is None else open_url

    with fetch(manifest_url, timeout) as response:
        headers = getattr(response, "headers", None)
        content_length = _content_length(headers)
        if (
            content_length is not None
            and content_length > MAX_MANIFEST_BYTES
        ):
            raise UpdateError("update manifest is too large")
        data = response.read(MAX_MANIFEST_BYTES + 1)

    if len(data) > MAX_MANIFEST_BYTES:
        raise UpdateError("update manifest is too large")
    try:
        raw = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise UpdateError("update manifest is not valid JSON") from error

    manifest = validate_update_manifest(raw)
    latest = manifest["version"]
    update_available = compare_versions(latest, current) > 0
    manual_required = compare_versions(
        current,
        manifest["minimumVersion"],
    ) < 0

    return {
        "schemaVersion": UPDATE_SCHEMA_VERSION,
        "currentVersion": current,
        "latestVersion": latest,
        "updateAvailable": update_available,
        "manualRequired": bool(
            update_available and manual_required
        ),
        "automaticAllowed": bool(
            update_available and not manual_required
        ),
        "manifest": manifest,
    }


def release_page_url(tag: str = "") -> str:
    base = (
        f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases"
    )
    text = str(tag or "").strip()
    if not text:
        return base
    if _TAG_RE.fullmatch(text) is None:
        raise UpdateError(f"invalid release tag: {tag!r}")
    return f"{base}/tag/{text}"


def detect_install_layout(root: str | Path) -> str:
    base = Path(root)
    if (base / "install-mode.txt").is_file():
        return "installed"
    if (base / "unins000.exe").is_file():
        return "installed"
    return "portable"


def read_current_version(root: str | Path) -> str:
    path = Path(root) / "VERSION"
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise UpdateError("VERSION file is missing") from error
    return normalize_version(value)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(DOWNLOAD_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def build_release_manifest(
    dist_dir: str | Path,
    version: str,
    *,
    tag: str | None = None,
    minimum_version: str = "0.2.0",
    notes: str = "",
    published_at: str | None = None,
) -> dict[str, Any]:
    normalized_version = normalize_version(version)
    release_tag = str(tag or f"v{normalized_version}").strip()
    if _TAG_RE.fullmatch(release_tag) is None:
        raise UpdateError(f"invalid release tag: {release_tag!r}")

    base_url = (
        f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}"
        f"/releases/download/{release_tag}"
    )
    dist = Path(dist_dir)
    assets: dict[str, dict[str, Any]] = {}
    for asset_key, filename in MANIFEST_ASSET_FILES.items():
        asset_path = dist / filename
        if not asset_path.is_file():
            raise UpdateError(
                f"release asset not found: {asset_path}"
            )
        size = asset_path.stat().st_size
        if size <= 0 or size > MAX_ASSET_BYTES:
            raise UpdateError(
                f"release asset has invalid size: {asset_path}"
            )
        assets[asset_key] = {
            "file": filename,
            "url": f"{base_url}/{filename}",
            "sha256": _sha256_file(asset_path),
            "size": size,
        }

    timestamp = published_at or (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    manifest = {
        "schemaVersion": UPDATE_SCHEMA_VERSION,
        "version": normalized_version,
        "minimumVersion": normalize_version(minimum_version),
        "tag": release_tag,
        "publishedAt": timestamp,
        "notes": str(notes or "").strip(),
        "assets": assets,
    }
    return validate_update_manifest(manifest)


def choose_update_asset(
    manifest: dict[str, Any],
    layout: str,
) -> tuple[str, dict[str, Any]]:
    key = "setup" if layout == "installed" else "portable"
    asset = manifest.get("assets", {}).get(key)
    if not isinstance(asset, dict):
        raise UpdateError(
            f"manifest has no asset for layout: {layout}"
        )
    return key, asset


def user_data_root(
    root: str | Path,
    environ: MutableMapping[str, str] | None = None,
) -> Path:
    environment = os.environ if environ is None else environ
    local_app_data = str(
        environment.get("LOCALAPPDATA") or ""
    ).strip()
    if local_app_data:
        return Path(local_app_data) / "EDA_AI_Fixer"
    return Path(root) / "data"


def update_cache_root(
    root: str | Path,
    environ: MutableMapping[str, str] | None = None,
) -> Path:
    return user_data_root(root, environ) / "updates"


def download_verified_asset(
    asset: dict[str, Any],
    destination: str | Path,
    *,
    open_url: Callable[[str, float], Any] | None = None,
    timeout: float = 120.0,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    expected_size = asset.get("size")
    expected_digest = str(asset.get("sha256") or "").lower()
    url = _validate_update_url(
        str(asset.get("url") or ""),
        require_release_path=True,
    )
    if (
        isinstance(expected_size, bool)
        or not isinstance(expected_size, int)
        or expected_size <= 0
        or _SHA256_RE.fullmatch(expected_digest) is None
    ):
        raise UpdateError("invalid expected asset metadata")

    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)

    if (
        target.is_file()
        and target.stat().st_size == expected_size
        and _sha256_file(target) == expected_digest
    ):
        return target

    fetch = _default_open_url if open_url is None else open_url
    fd, partial_name = tempfile.mkstemp(
        prefix=target.name + ".",
        suffix=".part",
        dir=str(target.parent),
    )
    os.close(fd)
    partial = Path(partial_name)

    digest = hashlib.sha256()
    total = 0
    try:
        with fetch(url, timeout) as response:
            headers = getattr(response, "headers", None)
            content_length = _content_length(headers)
            if (
                content_length is not None
                and content_length > expected_size
            ):
                raise UpdateError("download exceeds expected size")

            with partial.open("wb") as output:
                while True:
                    chunk = response.read(DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > expected_size:
                        raise UpdateError(
                            "download exceeds expected size"
                        )
                    output.write(chunk)
                    digest.update(chunk)
                    if progress is not None:
                        progress(total, expected_size)

        if total != expected_size:
            raise UpdateError(
                f"download size mismatch: expected {expected_size}, "
                f"got {total}"
            )
        actual_digest = digest.hexdigest()
        if actual_digest != expected_digest:
            raise UpdateError("download SHA256 mismatch")
        try:
            os.chmod(partial, 0o600)
        except OSError:
            pass
        os.replace(partial, target)
        return target
    finally:
        partial.unlink(missing_ok=True)


def stage_update(
    root: str | Path,
    check_result: dict[str, Any],
    layout: str,
    *,
    open_url: Callable[[str, float], Any] | None = None,
    progress: Callable[[int, int], None] | None = None,
    timeout: float = 120.0,
    environ: MutableMapping[str, str] | None = None,
) -> dict[str, Any]:
    if not check_result.get("automaticAllowed"):
        raise UpdateError("automatic update is not allowed")
    manifest = check_result.get("manifest")
    if not isinstance(manifest, dict):
        raise UpdateError("check result has no manifest")

    asset_key, asset = choose_update_asset(manifest, layout)
    destination = (
        update_cache_root(root, environ)
        / manifest["version"]
        / asset["file"]
    )
    staged_path = download_verified_asset(
        asset,
        destination,
        open_url=open_url,
        timeout=timeout,
        progress=progress,
    )
    return {
        "schemaVersion": UPDATE_SCHEMA_VERSION,
        "version": manifest["version"],
        "layout": layout,
        "assetKey": asset_key,
        "assetFile": asset["file"],
        "path": str(staged_path),
        "sha256": asset["sha256"],
        "size": asset["size"],
    }
