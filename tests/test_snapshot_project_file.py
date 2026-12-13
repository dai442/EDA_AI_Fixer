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

print("snapshot project-file tests passed")
