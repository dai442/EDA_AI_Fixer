#!/usr/bin/env python3
import importlib.util
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
run_source = (ROOT / "src" / "run.cpp").read_text(encoding="utf-8")
resume_source = (ROOT / "src" / "resume.cpp").read_text(encoding="utf-8")
plan_source = (ROOT / "src" / "plan.cpp").read_text(encoding="utf-8")
fix_source = (ROOT / "src" / "fix.cpp").read_text(encoding="utf-8")
safe_run_source = (ROOT / "src" / "safe_run.cpp").read_text(encoding="utf-8")
process_runner_header = (ROOT / "src" / "process_runner.hpp").read_text(
    encoding="utf-8"
)
eda_api_source = (ROOT / "src" / "eda_api.cpp").read_text(encoding="utf-8")
timeout_header = (ROOT / "src" / "process_timeout.hpp").read_text(
    encoding="utf-8"
)
detect_all_source = (ROOT / "scripts" / "detect_all.py").read_text(
    encoding="utf-8"
)
gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")

for pattern in (
    "build/",
    "runs/",
    "web/server.log",
    "models.json",
    "rules.json",
    "device-semantics.json",
    "__pycache__/",
    "*.pyc",
):
    assert pattern in gitignore, pattern
assert "src/agent\n" not in gitignore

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
assert "pcb_fingerprint_scope" in detect_all_source
assert "baseFingerprint" in detect_all_source
assert "subprocess_timeout_seconds" in detect_all_source
assert "timeout=300" not in detect_all_source
assert "timeout=180" not in detect_all_source
for source in (plan_source, run_source, resume_source):
    for field in (
        "baseFingerprint",
        "pcbIndex",
        "pcbName",
        "pcbUuid",
        "pcbScope",
    ):
        assert field in source, (field, source[:40])

assert "EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS" in timeout_header
for source in (
    fix_source,
    run_source,
    resume_source,
    safe_run_source,
    eda_api_source,
):
    assert "process_timeout.hpp" in source
    assert "timeout -k 10s 120s" not in source
assert "timeout -k 5s 300s" not in eda_api_source
assert "std::signal(SIGTERM" in safe_run_source
assert '"interrupted"' in safe_run_source
assert "run_process_capture(" in safe_run_source
assert "terminate_posix_child(" in process_runner_header
assert "CreateJobObjectW(" in process_runner_header
assert "TerminateJobObject(" in process_runner_header
for source in (fix_source, run_source, resume_source, safe_run_source):
    assert "process_runner.hpp" in source
    assert "popen(" not in source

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

previous_timeout = os.environ.get(
    "EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS"
)
try:
    os.environ.pop("EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS", None)
    assert module.subprocess_timeout_seconds() == 900
    os.environ["EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS"] = "120"
    assert module.subprocess_timeout_seconds() == 120
    os.environ["EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS"] = "invalid"
    assert module.subprocess_timeout_seconds() == 900
finally:
    if previous_timeout is None:
        os.environ.pop(
            "EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS", None
        )
    else:
        os.environ[
            "EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS"
        ] = previous_timeout

print("main pipeline multi-PCB contract tests passed")
