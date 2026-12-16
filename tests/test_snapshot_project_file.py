#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
from pathlib import Path

snapshot_bin = Path(sys.argv[1])

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    project = root / "project"
    project.mkdir()
    eprj3 = project / "demo.eprj3"
    eprj3.write_text('{"name":"demo"}\n', encoding="utf-8")
    schematic = project / "sch"
    schematic.mkdir()
    (schematic / "P1.esch2").write_text('{"page":"P1"}\n', encoding="utf-8")

    target = root / "snapshot"
    created = subprocess.run(
        [str(snapshot_bin), "create", "--project", str(eprj3),
         "--target", str(target)],
        text=True, capture_output=True, check=False,
    )
    assert created.returncode == 0, created.stderr or created.stdout
    assert (target / "demo.eprj3").exists()
    assert (target / "sch" / "P1.esch2").exists()

    compared = subprocess.run(
        [str(snapshot_bin), "compare", "--project", str(eprj3),
         "--root", str(target)],
        text=True, capture_output=True, check=False,
    )
    assert compared.returncode == 0, compared.stderr or compared.stdout
    compare_data = json.loads(compared.stdout)
    assert compare_data["identical"] is True

    eprj3.write_text('{"name":"modified"}\n', encoding="utf-8")
    rescue = root / "rescue"
    restored = subprocess.run(
        [str(snapshot_bin), "restore", "--project", str(eprj3),
         "--root", str(target), "--rescue", str(rescue), "--apply"],
        text=True, capture_output=True, check=False,
    )
    assert restored.returncode == 0, restored.stderr or restored.stdout
    assert eprj3.read_text(encoding="utf-8") == '{"name":"demo"}\n'



with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    archive = root / "demo.epro2"
    original_bytes = b"PK-demo-baseline"
    archive.write_bytes(original_bytes)

    target = root / "archive-snapshot"
    created = subprocess.run(
        [str(snapshot_bin), "create", "--project", str(archive),
         "--target", str(target)],
        text=True, capture_output=True, check=False,
    )
    assert created.returncode == 0, created.stderr or created.stdout
    created_data = json.loads(created.stdout)
    assert created_data["projectKind"] == "archive-file"
    assert (target / "demo.epro2").read_bytes() == original_bytes

    compared = subprocess.run(
        [str(snapshot_bin), "compare", "--project", str(archive),
         "--root", str(target)],
        text=True, capture_output=True, check=False,
    )
    assert compared.returncode == 0
    assert json.loads(compared.stdout)["identical"] is True

    modified_bytes = b"PK-demo-modified"
    archive.write_bytes(modified_bytes)
    compared = subprocess.run(
        [str(snapshot_bin), "compare", "--project", str(archive),
         "--root", str(target)],
        text=True, capture_output=True, check=False,
    )
    assert compared.returncode == 0
    assert json.loads(compared.stdout)["identical"] is False

    rescue = root / "demo.epro2-rescue-test"
    restored = subprocess.run(
        [str(snapshot_bin), "restore", "--project", str(archive),
         "--root", str(target), "--rescue", str(rescue), "--apply"],
        text=True, capture_output=True, check=False,
    )
    assert restored.returncode == 0, restored.stderr or restored.stdout
    assert archive.read_bytes() == original_bytes
    assert rescue.read_bytes() == modified_bytes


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
    created = subprocess.run(
        [str(snapshot_bin), "create", "--project", str(eprj3),
         "--target", str(target)],
        text=True, capture_output=True, check=False,
    )
    assert created.returncode == 0, created.stderr or created.stdout

    page.write_text('{"page":"mutated"}\n', encoding="utf-8")
    (project / "extra.txt").write_text("extra", encoding="utf-8")
    rescue = root / "rescue-in-place"
    restored = subprocess.run(
        [str(snapshot_bin), "restore", "--project", str(eprj3),
         "--root", str(target), "--rescue", str(rescue),
         "--apply", "--in-place"],
        text=True, capture_output=True, check=False,
    )
    assert restored.returncode == 0, restored.stderr or restored.stdout
    assert json.loads(restored.stdout)["inPlace"] is True
    assert page.read_text(encoding="utf-8") == '{"page":"P1"}\n'
    assert not (project / "extra.txt").exists()
    assert (rescue / "extra.txt").read_text(encoding="utf-8") == "extra"


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    archive = root / "demo.epro2"
    original = b"PK-in-place-original"
    archive.write_bytes(original)
    target = root / "snapshot"
    created = subprocess.run(
        [str(snapshot_bin), "create", "--project", str(archive),
         "--target", str(target)],
        text=True, capture_output=True, check=False,
    )
    assert created.returncode == 0, created.stderr or created.stdout
    modified = b"PK-in-place-modified"
    archive.write_bytes(modified)
    rescue = root / "archive-rescue"
    restored = subprocess.run(
        [str(snapshot_bin), "restore", "--project", str(archive),
         "--root", str(target), "--rescue", str(rescue),
         "--apply", "--in-place"],
        text=True, capture_output=True, check=False,
    )
    assert restored.returncode == 0, restored.stderr or restored.stdout
    assert json.loads(restored.stdout)["inPlace"] is True
    assert archive.read_bytes() == original
    assert rescue.read_bytes() == modified

print("snapshot project-file tests passed")
