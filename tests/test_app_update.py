#!/usr/bin/env python3
import io
import importlib.util
import json
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "eda_fixer_app_update",
    root / "scripts" / "app_update.py",
)
module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(module)


class FakeResponse:
    def __init__(self, data: bytes):
        self._stream = io.BytesIO(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self._stream.close()
        return False

    def read(self, size=-1):
        return self._stream.read(size)


def fake_opener(data: bytes):
    def open_url(url, timeout):
        return FakeResponse(data)
    return open_url


assert module.compare_versions("0.3.0", "0.2.9") > 0
assert module.compare_versions("0.3.0", "0.3.0") == 0
assert module.compare_versions("0.3.0", "0.3.1") < 0
assert module.compare_versions("0.3.0-alpha.1", "0.3.0") < 0
assert module.compare_versions(
    "0.3.0-alpha.2",
    "0.3.0-alpha.1",
) > 0

for invalid in [
    "darwin",
    "1.2",
    "01.2.3",
    "0.3.0-alpha..1",
]:
    try:
        module.normalize_version(invalid)
    except module.UpdateError:
        pass
    else:
        raise AssertionError(f"accepted invalid version: {invalid}")

for bad_url in [
    "http://github.com/dai442/EDA_AI_Fixer/releases/download/v0.3.0/a.exe",
    "https://example.com/asset.exe",
    "https://github.com/other/repo/releases/download/v0.3.0/a.exe",
    "https://github.com/dai442/EDA_AI_Fixer/releases/download/v0.3.0/a.exe?x=1",
]:
    try:
        module._validate_update_url(
            bad_url,
            require_release_path=True,
        )
    except module.UpdateError:
        pass
    else:
        raise AssertionError(f"accepted bad URL: {bad_url}")

module._validate_update_url(
    "https://release-assets.githubusercontent.com/github-production",
    require_release_path=False,
)

with tempfile.TemporaryDirectory() as temporary:
    directory = Path(temporary)
    dist = directory / "dist"
    dist.mkdir()
    setup_bytes = b"setup-binary"
    portable_bytes = b"portable-binary"
    (dist / "EDA-AI-Fixer-Setup.exe").write_bytes(setup_bytes)
    (dist / "EDA-AI-Fixer-portable.zip").write_bytes(portable_bytes)

    manifest = module.build_release_manifest(
        dist,
        "0.3.0",
        minimum_version="0.2.0",
        published_at="2026-12-21T00:00:00Z",
    )
    assert manifest["version"] == "0.3.0"
    assert manifest["minimumVersion"] == "0.2.0"
    assert manifest["assets"]["setup"]["size"] == len(setup_bytes)
    assert manifest["assets"]["portable"]["size"] == len(portable_bytes)

    manifest_bytes = json.dumps(manifest).encode("utf-8")
    check = module.check_for_update(
        "0.2.0",
        open_url=fake_opener(manifest_bytes),
    )
    assert check["updateAvailable"] is True
    assert check["automaticAllowed"] is True
    assert check["manualRequired"] is False

    same = module.check_for_update(
        "0.3.0",
        open_url=fake_opener(manifest_bytes),
    )
    assert same["updateAvailable"] is False
    assert same["automaticAllowed"] is False

    old = module.check_for_update(
        "0.4.0",
        open_url=fake_opener(manifest_bytes),
    )
    assert old["updateAvailable"] is False

    manual_manifest = module.build_release_manifest(
        dist,
        "0.3.0",
        minimum_version="0.3.0",
    )
    manual = module.check_for_update(
        "0.2.0",
        open_url=fake_opener(
            json.dumps(manual_manifest).encode("utf-8")
        ),
    )
    assert manual["manualRequired"] is True
    assert manual["automaticAllowed"] is False

    asset = manifest["assets"]["portable"]
    destination = directory / "download" / asset["file"]
    staged = module.download_verified_asset(
        asset,
        destination,
        open_url=fake_opener(portable_bytes),
    )
    assert staged.read_bytes() == portable_bytes
    assert not list(destination.parent.glob("*.part"))

    tampered = directory / "tampered" / asset["file"]
    try:
        module.download_verified_asset(
            asset,
            tampered,
            open_url=fake_opener(b"tampered-binary"),
        )
    except module.UpdateError as error:
        assert "size" in str(error).lower() or "sha" in str(error).lower()
    else:
        raise AssertionError("tampered download was accepted")
    assert not list(tampered.parent.glob("*.part"))

    environment = {"LOCALAPPDATA": str(directory / "local")}
    stage_result = module.stage_update(
        directory / "portable-root",
        check,
        "portable",
        open_url=fake_opener(portable_bytes),
        environ=environment,
    )
    assert stage_result["version"] == "0.3.0"
    assert stage_result["assetKey"] == "portable"
    assert Path(stage_result["path"]).read_bytes() == portable_bytes

    invalid = json.loads(json.dumps(manifest))
    invalid["assets"]["setup"]["url"] = "http://example.com/setup.exe"
    try:
        module.validate_update_manifest(invalid)
    except module.UpdateError:
        pass
    else:
        raise AssertionError("invalid manifest URL was accepted")

    invalid = json.loads(json.dumps(manifest))
    invalid["assets"]["portable"]["file"] = "evil.exe"
    try:
        module.validate_update_manifest(invalid)
    except module.UpdateError:
        pass
    else:
        raise AssertionError("unexpected asset filename was accepted")

print("app update core tests passed")
