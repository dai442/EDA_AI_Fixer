#!/usr/bin/env python3
import importlib.util
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
run_source = (ROOT / "src" / "run.cpp").read_text(encoding="utf-8")
resume_source = (ROOT / "src" / "resume.cpp").read_text(encoding="utf-8")
detect_all_source = (ROOT / "scripts" / "detect_all.py").read_text(
    encoding="utf-8"
)

for source in (run_source, resume_source):
    assert "scripts/detect_all.py" in source
    assert "--detect-bin" in source
    assert "--context-bin" in source
    assert "--session" in source
    assert "--project-id" in source
    assert "--schematic-name" in source
    assert "--page-name" in source
    assert "run_executable" in source

assert "pinned_context" in detect_all_source
assert "--schematic-name" in detect_all_source
assert "--page-name" in detect_all_source
assert "projectDesignators" in detect_all_source

spec = importlib.util.spec_from_file_location(
    "detect_all_contract",
    ROOT / "scripts" / "detect_all.py",
)
module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(module)
expected = (
    "D:/foo/bar.eprj3"
    if os.name == "nt"
    else "/mnt/d/foo/bar.eprj3"
)
assert module.normalize_project_path("D:/foo/bar.eprj3") == expected

print("main pipeline multi-PCB contract tests passed")
