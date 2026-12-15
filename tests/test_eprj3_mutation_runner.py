#!/usr/bin/env python3
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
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
                "ticket": 50,
            },
            "inner": {
                "docType": "SCH_PAGE",
                "uuid": "sheet-uuid",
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
        (output_dir / "eprj3-mutation-report.json").read_text(
            encoding="utf-8"
        )
    )
    assert report["schemaVersion"] == "eprj3-mutation-report-v1"
    assert report["mode"] == "dry-run"
    assert report["summary"]["mutationCount"] == 4
    assert report["summary"]["planned"] == 4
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
        output_dir / "eprj3-mutation-report.md"
    ).read_text(encoding="utf-8")
    assert "真实 .eprj3 变异报告" in markdown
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
            no_baseline_output / "eprj3-mutation-report.json"
        ).read_text(encoding="utf-8")
    )
    assert no_baseline_report["summary"]["planned"] == 3
    assert no_baseline_report["summary"]["skipped"] == 1
    skipped = next(
        item
        for item in no_baseline_report["cases"]
        if item["id"] == "disconnect_connected_pin"
    )
    assert skipped["status"] == "skipped"
    assert "baseline" in skipped["skipReason"]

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
    assert manifest(project_dir) == before

print("eprj3 mutation runner contract tests passed")
