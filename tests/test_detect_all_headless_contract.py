#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
import types
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "detect_all.py"
SOURCE = SCRIPT.read_text(encoding="utf-8")

spec = importlib.util.spec_from_file_location(
    "detect_all_headless_contract",
    SCRIPT,
)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

for marker in (
    "def open_headless_session(",
    "def close_headless_session(",
    "def prepare_windows_project_copy(",
    "convert_epro2_to_eprj3",
    "def project_needs_windows_copy(",
    "EDA_FIXER_SESSION_ID",
    "existing_session_id",
    '"open",',
    '"--headless",',
    '"session",',
    '"close",',
    '"--destroy",',
    "options[\"env\"] = env",
    "context_env[\"EDA_FIXER_SESSION_ID\"]",
    "shutil.rmtree(temporary_project_root)",
):
    assert marker in SOURCE, marker


class FakeHelper:
    def __init__(self, work_root, windows_path):
        self.work_root = work_root
        self.windows_path = windows_path
        self.calls = []

    def default_work_root(self):
        return self.work_root

    def to_windows_path(self, path):
        return self.windows_path

    def run_windows_cli(self, cli_path, arguments, timeout=120):
        self.calls.append((cli_path, list(arguments), timeout))
        if arguments and arguments[0] == "open":
            return {
                "ok": True,
                "value": {"sessionId": "session-1"},
            }
        return {"ok": True, "value": {}}


with tempfile.TemporaryDirectory() as temp_dir:
    temp = Path(temp_dir)
    work_root = temp / "win-work"
    work_root.mkdir()

    local_project = temp / "local" / "Demo.eprj3"
    local_project.parent.mkdir()
    local_project.write_text("{}", encoding="utf-8")

    fake = FakeHelper(
        work_root,
        "C:\\Users\\demo\\AppData\\Local\\Temp\\Demo.eprj3",
    )
    original_helper = module._cli_helper_module
    module._cli_helper_module = lambda: fake
    try:
        assert module.project_needs_windows_copy(
            local_project
        ) is False

        session_id = module.open_headless_session(
            "lceda-pro.exe",
            local_project,
            timeout=90,
        )
        assert session_id == "session-1"
        assert fake.calls[0][1] == [
            "open",
            "--path",
            fake.windows_path,
            "--headless",
        ]

        closed = module.close_headless_session(
            "lceda-pro.exe",
            session_id,
        )
        assert closed["ok"] is True
        assert fake.calls[-1][1] == [
            "session",
            "close",
            "--session",
            "session-1",
            "--destroy",
        ]

        # A Windows UNC path is transformed back to a WSL path for
        # copying, while C:\ paths are accepted by EasyEDA directly.
        unc = temp / "wsl-project" / "Demo.eprj3"
        unc.parent.mkdir()
        unc.write_text("{}", encoding="utf-8")
        fake.windows_path = (
            "\\\\wsl.localhost\\Ubuntu"
            + str(unc).replace("/", "\\")
        )
        assert module.project_needs_windows_copy(unc) is True

        fake.windows_path = (
            "C:\\Users\\demo\\AppData\\Local\\Temp\\Demo.eprj3"
        )
        assert module.project_needs_windows_copy(unc) is False
    finally:
        module._cli_helper_module = original_helper

    # Copy a full project directory while keeping its index name.
    source_project = temp / "source" / "EDA_FIXER_8Layer"
    (source_project / "pcb").mkdir(parents=True)
    index = source_project / "EDA_FIXER_8Layer.eprj3"
    index.write_text("{\"name\":\"demo\"}", encoding="utf-8")
    (source_project / "pcb" / "board.epcb2").write_text(
        "board",
        encoding="utf-8",
    )

    copy_helper = FakeHelper(
        work_root,
        "\\\\wsl.localhost\\Ubuntu\\tmp\\source\\"
        "EDA_FIXER_8Layer\\EDA_FIXER_8Layer.eprj3",
    )
    module._cli_helper_module = lambda: copy_helper
    try:
        copied_index, temporary_root = (
            module.prepare_windows_project_copy(index)
        )
        copied_path = Path(copied_index)
        assert copied_path.is_file()
        assert copied_path.name == index.name
        assert (copied_path.parent / "pcb" / "board.epcb2").read_text(
            encoding="utf-8"
        ) == "board"
        assert Path(temporary_root).parent == work_root
        assert Path(temporary_root).is_dir()
        shutil.rmtree(temporary_root)
        assert not Path(temporary_root).exists()
    finally:
        module._cli_helper_module = original_helper


with tempfile.TemporaryDirectory() as temp_dir:
    temp = Path(temp_dir)
    archive = temp / "Project.epro2"
    archive.write_bytes(b"dummy-archive")
    work_root = temp / "win-work"
    work_root.mkdir()

    helper = FakeHelper(work_root, "C:\\Temp\\Project.epro2")

    def resolve_layout(path, schematic_name="", page_name=""):
        helper.calls.append(("resolve", str(path)))
        return types.SimpleNamespace(kind="epro2")

    def convert_archive(layout, destination_parent, project_name):
        helper.calls.append(("convert", project_name))
        root = destination_parent / project_name
        root.mkdir(parents=True)
        index = root / f"{project_name}.eprj3"
        index.write_text("{}", encoding="utf-8")
        return types.SimpleNamespace(index_path=index)

    helper.resolve_project_layout = resolve_layout
    helper.convert_epro2_to_eprj3 = convert_archive
    original_helper = module._cli_helper_module
    module._cli_helper_module = lambda: helper
    try:
        converted, temporary_root = (
            module.prepare_windows_project_copy(archive)
        )
        converted_path = Path(converted)
        assert converted_path.is_file()
        assert converted_path.name == "converted-project.eprj3"
        assert ("convert", "converted-project") in helper.calls
        scoped_root = Path(temporary_root)
        assert scoped_root.parent == work_root
        shutil.rmtree(scoped_root)
    finally:
        module._cli_helper_module = original_helper

print("detect_all headless contract tests passed")
