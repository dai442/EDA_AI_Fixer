#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
from pathlib import Path


snapshot_bin = Path(sys.argv[1])


def invoke(*arguments):
    return subprocess.run(
        [str(snapshot_bin), *arguments],
        text=True,
        capture_output=True,
        check=False,
    )


def require_json(result, label):
    assert result.returncode == 0, (
        f"{label} failed: {result.stderr or result.stdout}"
    )
    return json.loads(result.stdout)


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    project = root / "project"
    project.mkdir()
    eprj3 = project / "demo.eprj3"
    eprj3.write_text('{"name":"demo"}\n', encoding="utf-8")
    page = project / "sch" / "P1.esch2"
    page.parent.mkdir()
    page.write_text('{"page":"P1"}\n', encoding="utf-8")

    target = root / "snapshot"
    require_json(
        invoke(
            "create",
            "--project",
            str(eprj3),
            "--target",
            str(target),
        ),
        "directory create",
    )

    baseline = require_json(
        invoke(
            "compare",
            "--project",
            str(eprj3),
            "--root",
            str(target),
        ),
        "directory baseline compare",
    )
    assert baseline["identical"] is True
    assert baseline["projectFingerprint"] == baseline["snapshotFingerprint"]
    baseline_fingerprint = baseline["projectFingerprint"]
    assert len(baseline_fingerprint) == 64

    page.write_text('{"page":"mutated"}\n', encoding="utf-8")
    extra = project / "external.txt"
    extra.write_text("external-1", encoding="utf-8")

    changed = require_json(
        invoke(
            "compare",
            "--project",
            str(eprj3),
            "--root",
            str(target),
        ),
        "directory changed compare",
    )
    assert changed["identical"] is False
    changed_fingerprint = changed["projectFingerprint"]
    assert changed_fingerprint != baseline_fingerprint
    assert changed_fingerprint != changed["snapshotFingerprint"]

    rescue_dry = root / "rescue-dry"
    wrong_dry = invoke(
        "restore",
        "--project",
        str(eprj3),
        "--root",
        str(target),
        "--rescue",
        str(rescue_dry),
        "--expect-fingerprint",
        baseline_fingerprint,
    )
    assert wrong_dry.returncode != 0
    assert "fingerprint" in wrong_dry.stderr.lower()
    assert not rescue_dry.exists()
    assert page.read_text(encoding="utf-8") == '{"page":"mutated"}\n'
    assert extra.read_text(encoding="utf-8") == "external-1"

    extra.write_text("external-2", encoding="utf-8")
    external = require_json(
        invoke(
            "compare",
            "--project",
            str(eprj3),
            "--root",
            str(target),
        ),
        "directory external compare",
    )
    external_fingerprint = external["projectFingerprint"]
    assert external_fingerprint != changed_fingerprint

    rescue_conflict = root / "rescue-conflict"
    conflict = invoke(
        "restore",
        "--project",
        str(eprj3),
        "--root",
        str(target),
        "--rescue",
        str(rescue_conflict),
        "--expect-fingerprint",
        changed_fingerprint,
        "--apply",
    )
    assert conflict.returncode != 0
    assert "fingerprint" in conflict.stderr.lower()
    assert not rescue_conflict.exists()
    assert page.read_text(encoding="utf-8") == '{"page":"mutated"}\n'
    assert extra.read_text(encoding="utf-8") == "external-2"

    rescue_ok = root / "rescue-ok"
    restored = require_json(
        invoke(
            "restore",
            "--project",
            str(eprj3),
            "--root",
            str(target),
            "--rescue",
            str(rescue_ok),
            "--expect-fingerprint",
            external_fingerprint,
            "--apply",
        ),
        "directory expected restore",
    )
    assert restored["ok"] is True
    assert page.read_text(encoding="utf-8") == '{"page":"P1"}\n'
    assert not extra.exists()
    assert (rescue_ok / "external.txt").read_text(encoding="utf-8") == "external-2"

    after = require_json(
        invoke(
            "compare",
            "--project",
            str(eprj3),
            "--root",
            str(target),
        ),
        "directory restored compare",
    )
    assert after["identical"] is True
    assert after["projectFingerprint"] == baseline_fingerprint


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    archive = root / "demo.epro2"
    original = b"PK-original"
    archive.write_bytes(original)

    target = root / "snapshot"
    require_json(
        invoke(
            "create",
            "--project",
            str(archive),
            "--target",
            str(target),
        ),
        "archive create",
    )

    baseline = require_json(
        invoke(
            "compare",
            "--project",
            str(archive),
            "--root",
            str(target),
        ),
        "archive baseline compare",
    )
    assert baseline["identical"] is True
    assert baseline["projectFingerprint"] == baseline["snapshotFingerprint"]
    baseline_fingerprint = baseline["projectFingerprint"]

    archive.write_bytes(b"PK-changed")
    changed = require_json(
        invoke(
            "compare",
            "--project",
            str(archive),
            "--root",
            str(target),
        ),
        "archive changed compare",
    )
    changed_fingerprint = changed["projectFingerprint"]
    assert changed_fingerprint != baseline_fingerprint

    archive.write_bytes(b"PK-external")
    external = require_json(
        invoke(
            "compare",
            "--project",
            str(archive),
            "--root",
            str(target),
        ),
        "archive external compare",
    )
    external_fingerprint = external["projectFingerprint"]
    assert external_fingerprint != changed_fingerprint

    rescue_conflict = root / "archive-conflict"
    conflict = invoke(
        "restore",
        "--project",
        str(archive),
        "--root",
        str(target),
        "--rescue",
        str(rescue_conflict),
        "--expect-fingerprint",
        changed_fingerprint,
        "--apply",
    )
    assert conflict.returncode != 0
    assert "fingerprint" in conflict.stderr.lower()
    assert not rescue_conflict.exists()
    assert archive.read_bytes() == b"PK-external"

    rescue_ok = root / "archive-ok"
    restored = require_json(
        invoke(
            "restore",
            "--project",
            str(archive),
            "--root",
            str(target),
            "--rescue",
            str(rescue_ok),
            "--expect-fingerprint",
            external_fingerprint,
            "--apply",
        ),
        "archive expected restore",
    )
    assert restored["ok"] is True
    assert archive.read_bytes() == original
    assert rescue_ok.read_bytes() == b"PK-external"

print("snapshot fingerprint contract tests passed")
