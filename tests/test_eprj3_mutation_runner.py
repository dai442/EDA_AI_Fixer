#!/usr/bin/env python3
import hashlib
import importlib.util
import json
import copy
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


root = Path(__file__).resolve().parents[1]
runner_path = root / "scripts" / "eprj3_mutation_runner.py"

spec = importlib.util.spec_from_file_location(
    "eprj3_mutation_runner", runner_path
)
runner = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = runner
spec.loader.exec_module(runner)


def write_fixture(project_dir: Path, baseline_path: Path) -> None:
    (project_dir / "sch" / "Main").mkdir(parents=True)
    index = {
        "name": "demo",
        "default_sheet": "sheet-uuid",
        "profile": {
            "schematics": {
                "sch-uuid": {
                    "uuid": "sch-uuid",
                    "name": "Main",
                }
            },
            "sheets": {
                "sheet-uuid": {
                    "uuid": "sheet-uuid",
                    "title": "P1",
                    "schematic_uuid": "sch-uuid",
                }
            },
        },
    }
    (project_dir / "demo.eprj3").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    records = [
        {
            "outer": {
                "type": "DOCHEAD",
                "ticket": 1,
            },
            "inner": {
                "docType": "SYMBOL",
                "uuid": "symbol-uuid",
            },
        },
        {
            "outer": {
                "type": "COMPONENT",
                "ticket": 2,
                "id": "library-component",
            },
            "inner": {"partId": "lib", "x": 0, "y": 0},
        },
        {
            "outer": {
                "type": "DOCHEAD",
                "ticket": 40,
            },
            "inner": {
                "docType": "SCH",
                "uuid": "sch-uuid",
            },
        },
        {
            "outer": {
                "type": "META",
                "ticket": 41,
                "id": "META",
            },
            "inner": {
                "title": "Main",
            },
        },
        {
            "outer": {
                "type": "DOCHEAD",
                "ticket": 50,
            },
            "inner": {
                "docType": "SCH_PAGE",
                "uuid": "sheet-uuid",
            },
        },
        {
            "outer": {
                "type": "META",
                "ticket": 51,
                "id": "META",
            },
            "inner": {
                "title": "P1",
                "schematic": "sch-uuid",
            },
        },
        {
            "outer": {
                "type": "COMPONENT",
                "ticket": 60,
                "id": "comp-u1",
            },
            "inner": {
                "partId": "p-u1",
                "x": 100,
                "y": 100,
                "attrs": {
                    "DeviceName": json.dumps(
                        {"name": "IC-A"}
                    )
                },
            },
        },
        {
            "outer": {
                "type": "ATTR",
                "ticket": 61,
                "id": "attr-u1-des",
            },
            "inner": {
                "key": "Designator",
                "value": "U1",
                "parentId": "comp-u1",
            },
        },
        {
            "outer": {
                "type": "COMPONENT",
                "ticket": 62,
                "id": "comp-u2",
            },
            "inner": {
                "partId": "p-u2",
                "x": 200,
                "y": 100,
                "attrs": {
                    "DeviceName": json.dumps(
                        {"name": "IC-B"}
                    )
                },
            },
        },
        {
            "outer": {
                "type": "ATTR",
                "ticket": 63,
                "id": "attr-u2-des",
            },
            "inner": {
                "key": "Designator",
                "value": "U2",
                "parentId": "comp-u2",
            },
        },
        {
            "outer": {
                "type": "WIRE",
                "ticket": 70,
                "id": "wire-u1",
            },
            "inner": {"zIndex": 5},
        },
        {
            "outer": {
                "type": "LINE",
                "ticket": 71,
                "id": "line-u1-a",
            },
            "inner": {
                "startX": 100,
                "startY": 100,
                "endX": 120,
                "endY": 100,
                "lineGroup": "wire-u1",
                "yAxisDirection": "up",
            },
        },
        {
            "outer": {
                "type": "LINE",
                "ticket": 72,
                "id": "line-u1-b",
            },
            "inner": {
                "startX": 120,
                "startY": 100,
                "endX": 120,
                "endY": 120,
                "lineGroup": "wire-u1",
                "yAxisDirection": "up",
            },
        },
        {
            "outer": {
                "type": "ATTR",
                "ticket": 73,
                "id": "attr-net-u1",
            },
            "inner": {
                "key": "NET",
                "value": "SIG1",
                "parentId": "wire-u1",
            },
        },
        {
            "outer": {
                "type": "WIRE",
                "ticket": 80,
                "id": "wire-u2",
            },
            "inner": {"zIndex": 6},
        },
        {
            "outer": {
                "type": "LINE",
                "ticket": 81,
                "id": "line-u2-a",
            },
            "inner": {
                "startX": 200,
                "startY": 100,
                "endX": 220,
                "endY": 100,
                "lineGroup": "wire-u2",
                "yAxisDirection": "up",
            },
        },
        {
            "outer": {
                "type": "DOCHEAD",
                "ticket": 99,
            },
            "inner": {
                "docType": "DEVICE",
                "uuid": "device-uuid",
            },
        },
    ]
    lines = [
        f"{json.dumps(item['outer'], separators=(',', ':'))}"
        f"||{json.dumps(item['inner'], ensure_ascii=False, separators=(',', ':'))}|"
        for item in records
    ]
    (project_dir / "sch" / "Main" / "P1.esch2").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )

    baseline = {
        "ok": True,
        "issues": [],
        "components": [
            {
                "designator": "U1",
                "componentName": "IC-A",
                "primitiveId": "comp-u1",
                "pins": [
                    {
                        "pinId": "comp-u1-pin1",
                        "pinNumber": "1",
                        "noConnected": False,
                        "x": 100,
                        "y": 100,
                    }
                ],
            },
            {
                "designator": "U2",
                "componentName": "IC-B",
                "primitiveId": "comp-u2",
                "pins": [
                    {
                        "pinId": "comp-u2-pin1",
                        "pinNumber": "1",
                        "noConnected": False,
                        "x": 200,
                        "y": 100,
                    }
                ],
            },
        ],
    }
    baseline_path.write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def manifest(path: Path) -> dict[str, str]:
    return {
        item.relative_to(path).as_posix(): hashlib.sha256(
            item.read_bytes()
        ).hexdigest()
        for item in sorted(path.rglob("*"))
        if item.is_file()
    }


with tempfile.TemporaryDirectory() as temp:
    workspace = Path(temp)
    project_dir = workspace / "demo-project"
    baseline_path = workspace / "baseline-detect.json"
    write_fixture(project_dir, baseline_path)
    before = manifest(project_dir)

    output_dir = workspace / "report"
    completed = subprocess.run(
        [
            sys.executable,
            str(runner_path),
            "--project",
            str(project_dir),
            "--baseline-detect",
            str(baseline_path),
            "--dry-run",
            "--output-dir",
            str(output_dir),
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, (
        f"dry-run failed\nstdout:\n{completed.stdout}\n"
        f"stderr:\n{completed.stderr}"
    )

    report = json.loads(
        (output_dir / "mutation-report.json").read_text(
            encoding="utf-8"
        )
    )
    assert report["schemaVersion"] == "project-mutation-report-v1"
    assert report["mode"] == "dry-run"
    assert report["summary"]["mutationCount"] == 5
    assert report["summary"]["planned"] == 5
    assert report["summary"]["skipped"] == 0
    assert report["summary"]["sourceUnchanged"] is True
    assert [item["id"] for item in report["cases"]] == list(
        runner.MUTATION_IDS
    )
    assert all(
        item["status"] == "planned" and item["appendedRecords"] > 0
        for item in report["cases"]
    )
    assert manifest(project_dir) == before

    markdown = (
        output_dir / "mutation-report.md"
    ).read_text(encoding="utf-8")
    assert "真实工程变异报告" in markdown
    assert "duplicate_designator" in markdown

    no_baseline_output = workspace / "no-baseline"
    no_baseline = subprocess.run(
        [
            sys.executable,
            str(runner_path),
            "--project",
            str(project_dir),
            "--dry-run",
            "--output-dir",
            str(no_baseline_output),
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert no_baseline.returncode == 0, no_baseline.stderr
    no_baseline_report = json.loads(
        (
            no_baseline_output / "mutation-report.json"
        ).read_text(encoding="utf-8")
    )
    assert no_baseline_report["summary"]["planned"] == 3
    assert no_baseline_report["summary"]["skipped"] == 2
    skipped_cases = {
        item["id"]: item
        for item in no_baseline_report["cases"]
        if item["status"] == "skipped"
    }
    assert set(skipped_cases) == {
        "disconnect_connected_pin",
        "inject_dangling_wire",
    }
    assert all(
        "baseline" in item["skipReason"]
        for item in skipped_cases.values()
    )

    layout = runner.resolve_project_layout(str(project_dir))
    view = runner.analyze_document(
        layout.source_file, layout.sheet_uuid
    )
    baseline_detect = json.loads(
        baseline_path.read_text(encoding="utf-8")
    )
    plans = runner.build_all_mutation_plans(
        view,
        baseline_detect,
        set(runner.MUTATION_IDS),
    )
    plans_by_id = {plan.mutation_id: plan for plan in plans}
    dangling_net_name = plans_by_id[
        "inject_dangling_wire"
    ].metadata["netName"]
    assert dangling_net_name.startswith("MUT_DANGLING_")
    assert dangling_net_name != "SIG1"

    connected_baseline = copy.deepcopy(baseline_detect)
    connected_baseline["design"] = {
        "netMembers": {
            "SIG1": [
                {"designator": "U1", "pinNumber": "1"}
            ],
            "SIG2": [
                {"designator": "U2", "pinNumber": "1"}
            ],
        }
    }
    fallback_plan = runner.plan_inject_dangling_wire(
        view, connected_baseline
    )
    assert fallback_plan.planned
    assert (
        fallback_plan.metadata["disconnectedExistingConnection"]
        is True
    )
    assert fallback_plan.metadata["netName"].startswith(
        "MUT_DANGLING_"
    )

    for plan in plans:
        assert plan.planned
        for raw_line in plan.lines:
            parsed = runner.parse_log_line(raw_line, 0)
            assert parsed is not None
            assert parsed.ticket > view.max_ticket

    copies_root = workspace / "manual-copies"
    for plan in plans:
        case_name = "case_" + plan.mutation_id
        destination = copies_root / case_name
        new_index = runner.prepare_project_copy(
            layout,
            destination,
            case_name,
            insertion_lines=plan.lines,
        )
        assert new_index.name == case_name + ".eprj3"
        index_data = json.loads(
            new_index.read_text(encoding="utf-8")
        )
        assert index_data["name"] == case_name
        mutated_file = destination / layout.source_relpath
        runner.validate_applied_mutation(
            mutated_file,
            layout.sheet_uuid,
            plan,
        )
        mutated_view = runner.analyze_document(
            mutated_file, layout.sheet_uuid
        )
        if plan.mutation_id == "duplicate_designator":
            record = mutated_view.effective[
                ("ATTR", "attr-u1-des")
            ]
            assert record.inner["value"] == "U2"
        elif plan.mutation_id == "unassigned_designator":
            record = mutated_view.effective[
                ("ATTR", "attr-u2-des")
            ]
            assert record.inner["value"] == ""
        elif plan.mutation_id == "disconnect_connected_pin":
            assert ("LINE", "line-u1-a") not in mutated_view.effective
            assert ("WIRE", "wire-u1") in mutated_view.effective
            assert ("ATTR", "attr-net-u1") in mutated_view.effective
        elif plan.mutation_id == "inject_dangling_wire":
            assert (
                plan.metadata["disconnectedExistingConnection"]
                is True
            )
            assert "line-u1-a" in plan.metadata[
                "deletedLineIds"
            ]
            assert ("LINE", "line-u1-a") not in mutated_view.effective
            wire_id = plan.metadata["wireId"]
            assert ("WIRE", wire_id) in mutated_view.effective
            for line_id in plan.metadata["lineIds"]:
                assert ("LINE", line_id) in mutated_view.effective
            net_attr = mutated_view.effective[
                ("ATTR", plan.metadata["netAttrId"])
            ]
            assert net_attr.inner["key"] == "NET"
            assert net_attr.inner["parentId"] == wire_id
            assert net_attr.inner["value"] == plan.metadata["netName"]
        elif plan.mutation_id == "inject_floating_wire":
            wire_id = plan.metadata["wireId"]
            assert ("WIRE", wire_id) in mutated_view.effective
            for line_id in plan.metadata["lineIds"]:
                assert ("LINE", line_id) in mutated_view.effective

        raw_lines = mutated_file.read_text(
            encoding="utf-8"
        ).splitlines()
        trailing_doc_index = next(
            index
            for index, line in enumerate(raw_lines)
            if '"docType":"DEVICE"' in line
        )
        appended_index = raw_lines.index(plan.lines[0])
        assert appended_index < trailing_doc_index

    duplicate_plan = plans_by_id["duplicate_designator"]
    duplicate_detect = {
        "issues": [
            {
                "code": "DUPLICATE_DESIGNATOR",
                "designator": "U2",
                "fingerprint": "duplicate-u2",
                "primitiveIds": ["comp-u1", "comp-u2"],
            }
        ]
    }
    duplicate_eval = runner.evaluate_detection(
        duplicate_plan,
        baseline_detect,
        duplicate_detect,
    )
    assert duplicate_eval["status"] == "caught"

    missing_eval = runner.evaluate_detection(
        duplicate_plan,
        baseline_detect,
        {"issues": []},
    )
    assert missing_eval["status"] == "missed"

    disconnect_plan = plans_by_id["disconnect_connected_pin"]
    disconnect_eval = runner.evaluate_detection(
        disconnect_plan,
        baseline_detect,
        {
            "issues": [
                {
                    "code": "PIN_NO_NET_NO_NC",
                    "designator": "U1",
                    "fingerprint": "rule=PIN_NO_NET_NO_NC|pins=U1.1",
                    "primitiveIds": ["comp-u1-pin1"],
                    "evidence": {"pinNumber": "1"},
                }
            ]
        },
    )
    assert disconnect_eval["status"] == "caught"

    floating_plan = plans_by_id["inject_floating_wire"]
    floating_eval = runner.evaluate_detection(
        floating_plan,
        baseline_detect,
        {
            "issues": [
                {
                    "code": "SHOWFLOATING",
                    "fingerprint": (
                        "rule=SHOWFLOATING|primitives="
                        + floating_plan.metadata["wireId"]
                    ),
                    "primitiveIds": [
                        floating_plan.metadata["wireId"]
                    ],
                    "source": "native-drc",
                }
            ]
        },
    )
    assert floating_eval["status"] == "caught"

    dangling_plan = plans_by_id["inject_dangling_wire"]
    dangling_eval = runner.evaluate_detection(
        dangling_plan,
        baseline_detect,
        {
            "issues": [
                {
                    "code": "DANGLING_WIRE",
                    "fingerprint": (
                        "rule=SHOWDANDLING|primitives="
                        + dangling_plan.metadata["wireId"]
                    ),
                    "primitiveIds": [
                        dangling_plan.metadata["wireId"]
                    ],
                    "source": "native-drc",
                }
            ]
        },
    )
    assert dangling_eval["status"] == "caught"
    assert manifest(project_dir) == before

    positional_output = workspace / "positional"
    positional = subprocess.run(
        [
            sys.executable,
            str(runner_path),
            str(project_dir),
            "--baseline-detect",
            str(baseline_path),
            "--dry-run",
            "--output-dir",
            str(positional_output),
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert positional.returncode == 0, positional.stderr
    positional_report = json.loads(
        (
            positional_output / "mutation-report.json"
        ).read_text(encoding="utf-8")
    )
    assert positional_report["summary"]["planned"] == 5

    assert (
        runner.discover_project_path("", search_root=workspace).resolve()
        == project_dir.resolve()
    )
    fake_cli = workspace / "fake-lceda-pro"
    fake_cli.write_text("stub", encoding="utf-8")
    assert (
        Path(runner.discover_eda_cli(str(fake_cli))).resolve()
        == fake_cli.resolve()
    )
    source_code = runner_path.read_text(encoding="utf-8")
    assert "23012" not in source_code
    assert "runs/179708" not in source_code

    archive_path = workspace / "demo.epro2"
    page_text = (
        project_dir / "sch" / "Main" / "P1.esch2"
    ).read_text(encoding="utf-8")
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(
            "project2.json",
            json.dumps({"title": "demo"}) + "\n",
        )
        archive.writestr("demo.epru", page_text)
    archive_hash = hashlib.sha256(archive_path.read_bytes()).hexdigest()

    archive_layout = runner.resolve_project_layout(str(archive_path))
    assert archive_layout.kind == "epro2"
    assert archive_layout.schematic_name == "Main"
    assert archive_layout.page_name == "P1"
    assert archive_layout.source_relpath.name == "demo.epru"

    archive_output = workspace / "archive-report"
    archive_run = subprocess.run(
        [
            sys.executable,
            str(runner_path),
            str(archive_path),
            "--baseline-detect",
            str(baseline_path),
            "--dry-run",
            "--output-dir",
            str(archive_output),
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert archive_run.returncode == 0, archive_run.stderr
    archive_report = json.loads(
        (
            archive_output / "mutation-report.json"
        ).read_text(encoding="utf-8")
    )
    assert archive_report["project"]["projectKind"] == "epro2"
    assert archive_report["summary"]["planned"] == 5
    assert archive_report["summary"]["sourceUnchanged"] is True

    archive_view_path, archive_text = runner.layout_source_text(
        archive_layout
    )
    archive_view = runner.analyze_document(
        archive_view_path,
        archive_layout.sheet_uuid,
        text=archive_text,
    )
    archive_plans = runner.build_all_mutation_plans(
        archive_view,
        baseline_detect,
        set(runner.MUTATION_IDS),
    )
    archive_copies = workspace / "archive-copies"
    for plan in archive_plans:
        case_name = "archive_" + plan.mutation_id
        copied_archive = runner.prepare_project_copy(
            archive_layout,
            archive_copies / case_name,
            case_name,
            insertion_lines=plan.lines,
        )
        assert copied_archive.suffix == ".epro2"
        with zipfile.ZipFile(copied_archive) as copied_zip:
            assert copied_zip.testzip() is None
            project_document = json.loads(
                copied_zip.read("project2.json").decode("utf-8")
            )
            assert project_document["title"] == "demo"
        member, mutated_text = runner.read_epro2_log(copied_archive)
        assert member == "demo.epru"
        runner.validate_applied_mutation(
            Path(member),
            archive_layout.sheet_uuid,
            plan,
            text=mutated_text,
        )
    baseline_copy = runner.prepare_project_copy(
        archive_layout,
        archive_copies / "archive_baseline",
        "archive_baseline",
    )
    baseline_member, baseline_text = runner.read_epro2_log(
        baseline_copy
    )
    assert baseline_member == "demo.epru"
    assert baseline_text == archive_text
    assert (
        hashlib.sha256(archive_path.read_bytes()).hexdigest()
        == archive_hash
    )

    context_source = (
        root / "src" / "context.cpp"
    ).read_text(encoding="utf-8")
    assert "EDA_FIXER_SESSION_ID" in context_source

    original_subprocess_run = runner.subprocess.run
    captured_env = {}

    def fake_subprocess_run(command, **kwargs):
        if any(
            str(part).endswith("detect_all.py")
            for part in command
        ):
            captured_env.update(kwargs.get("env", {}))
            return subprocess.CompletedProcess(
                command,
                0,
                stdout='{"ok": true, "issues": []}\n',
                stderr="",
            )
        return original_subprocess_run(command, **kwargs)

    try:
        runner.subprocess.run = fake_subprocess_run
        detected = runner.run_detect(
            Path("copy.epro2"),
            archive_layout,
            "cli",
            30,
            session_id="forced-session",
        )
    finally:
        runner.subprocess.run = original_subprocess_run
    assert detected["ok"] is True
    assert (
        captured_env.get("EDA_FIXER_SESSION_ID")
        == "forced-session"
    )

    original_cli = runner.run_windows_cli
    original_detect = runner.run_detect
    cli_calls = []

    def fake_cli(cli_path, arguments, *, timeout=120):
        cli_calls.append(list(arguments))
        if arguments[0] == "open":
            return {
                "ok": True,
                "value": {"sessionId": "headless-session"},
            }
        return {"ok": True}

    def fake_detect(
        index_path,
        layout,
        cli_path,
        timeout,
        session_id="",
    ):
        cli_calls.append(["detect", session_id])
        return {"ok": True, "issues": []}

    try:
        runner.run_windows_cli = fake_cli
        runner.run_detect = fake_detect
        _, cleanup = runner.run_managed_detection(
            Path("copy.epro2"),
            archive_layout,
            "cli",
            30,
            headless=True,
        )
    finally:
        runner.run_windows_cli = original_cli
        runner.run_detect = original_detect
    open_call = cli_calls[0]
    assert open_call[0] == "open"
    assert "--headless" in open_call
    assert ["detect", "headless-session"] in cli_calls
    close_call = cli_calls[-1]
    assert close_call[:3] == ["session", "close", "--session"]
    assert cleanup["closed"] is True

print("project mutation runner contract tests passed")
