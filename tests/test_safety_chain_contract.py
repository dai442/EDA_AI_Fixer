#!/usr/bin/env python3
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
cmake_source = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
propose_source = (ROOT / "src" / "propose.cpp").read_text(encoding="utf-8")
set_value_source = (ROOT / "src" / "set_value.cpp").read_text(
    encoding="utf-8"
)
rename_source = (ROOT / "src" / "rename_designator.cpp").read_text(
    encoding="utf-8"
)

for legacy_target in ("agent", "test_api", "test_llm"):
    assert not re.search(
        rf"\badd_(?:executable|eda_target)\(\s*{legacy_target}\b",
        cmake_source,
    ), f"legacy target must not be built: {legacy_target}"

mutation_files = []
for source_path in sorted((ROOT / "src").glob("*.cpp")):
    source = source_path.read_text(encoding="utf-8")
    if (
        "sch_SourcePrimitiveComponent.update" in source
        or "waitForPersistReady" in source
    ):
        mutation_files.append(source_path.name)

assert mutation_files == ["apply_plan.cpp"], (
    f"unexpected EDA mutation entry points: {mutation_files}"
)

assert "proposal-only" in propose_source
assert '"mode", "applied"' not in propose_source
assert "propose is read-only" in propose_source
assert "read-only preflight" in set_value_source
assert "set_value is read-only" in set_value_source
assert "read-only preflight" in rename_source
assert "rename_designator is read-only" in rename_source

binary_expectations = [
    (1, "propose"),
    (2, "set_value"),
    (3, "rename_designator"),
]
for index, name in binary_expectations:
    if len(sys.argv) <= index:
        continue
    binary = Path(sys.argv[index])
    result = subprocess.run(
        [str(binary), "--apply"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=10,
    )
    assert result.returncode != 0, (
        f"{name} --apply must be rejected\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "read-only" in result.stderr.lower(), (
        f"{name} --apply returned unexpected error:\n{result.stderr}"
    )

print("safety-chain write-boundary contract tests passed")
