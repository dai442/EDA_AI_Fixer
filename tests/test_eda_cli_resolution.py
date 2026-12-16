#!/usr/bin/env python3
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
helper = Path(sys.argv[1]).resolve()

for source_path in sorted((ROOT / "src").glob("*.cpp")) + sorted(
    (ROOT / "src").glob("*.hpp")
):
    source = source_path.read_text(encoding="utf-8")
    for forbidden in (
        "23012",
        "jialichuang",
        "lixiangongcheng",
        "/mnt/d/Users",
    ):
        assert forbidden not in source, (
            f"personal/hard-coded path marker {forbidden!r} "
            f"found in {source_path.name}"
        )

expected_users = (
    "apply_plan.cpp",
    "context.cpp",
    "detect.cpp",
    "fix.cpp",
    "inspect.cpp",
    "propose.cpp",
    "rename_designator.cpp",
    "resume.cpp",
    "run.cpp",
    "safe_run.cpp",
    "set_value.cpp",
    "visual_capture.cpp",
)
for name in expected_users:
    source = (ROOT / "src" / name).read_text(encoding="utf-8")
    assert '#include "eda_cli.hpp"' in source, name
    assert "eda_fixer::default_eda_cli()" in source, name
    assert 'getenv("EDA_CLI")' not in source, name

assert not (ROOT / "src" / "agent.cpp").exists()


def resolve(overrides):
    env = os.environ.copy()
    for name in (
        "EDA_CLI",
        "LOCALAPPDATA",
        "HOME",
        "PATH",
    ):
        env.pop(name, None)
    env.update(overrides)
    result = subprocess.run(
        [str(helper)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


explicit = "/opt/custom-eda-cli"
assert resolve({"EDA_CLI": explicit}) == explicit

with tempfile.TemporaryDirectory() as temp:
    temp_path = Path(temp)
    fake = temp_path / "lceda-pro"
    fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)

    assert resolve({"PATH": str(temp_path)}) == str(fake)
    assert resolve(
        {"EDA_CLI": "lceda-pro", "PATH": str(temp_path)}
    ) == str(fake)
    assert resolve(
        {"EDA_CLI": "~/custom-eda-cli", "HOME": str(temp_path)}
    ) == str(temp_path / "custom-eda-cli")

print("EDA CLI resolution tests passed")
