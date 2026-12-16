#!/usr/bin/env python3
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path


root = Path(__file__).resolve().parents[1]
script_path = root / "scripts" / "repair_evaluation.py"
sys.path.insert(0, str(root / "scripts"))

spec = importlib.util.spec_from_file_location(
    "repair_evaluation", script_path
)
repair = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = repair
spec.loader.exec_module(repair)


auto_route = repair.decide_repair_route(
    "duplicate_designator",
    {
        "status": "ready_for_auto",
        "code": "DUPLICATE_DESIGNATOR",
        "selectedAction": "rename_designator",
        "autoRepairable": True,
        "allowedActions": ["rename_designator"],
    },
)
assert auto_route["decision"] == "auto_repair"
assert auto_route["executable"] is True
assert auto_route["requiresApproval"] is False

disconnect_route = repair.decide_repair_route(
    "disconnect_connected_pin",
    {
        "status": "awaiting_approval",
        "code": "PIN_NO_NET_NO_NC",
        "allowedActions": ["connect_pin", "set_no_connect"],
    },
)
assert disconnect_route["action"] == "set_no_connect"
assert disconnect_route["requiresApproval"] is True

dangling_route = repair.decide_repair_route(
    "inject_dangling_wire",
    {
        "status": "awaiting_approval",
        "code": "DANGLING_WIRE",
        "allowedActions": ["remove_dangling_wire"],
    },
)
assert dangling_route["action"] == "remove_dangling_wire"
assert dangling_route["requiresApproval"] is True

assert repair.decide_repair_route(
    "unassigned_designator",
    {
        "status": "blocked",
        "code": "UNASSIGNED_DESIGNATOR",
        "allowedActions": [],
    },
)["decision"] == "planner_blocked"

assert repair.decide_repair_route(
    "inject_floating_wire",
    {
        "status": "blocked",
        "code": "SHOWFLOATING",
        "allowedActions": [],
    },
)["decision"] == "policy_refused"

with tempfile.TemporaryDirectory() as temp:
    case_dir = Path(temp)
    blocked_plan = {
        "ok": True,
        "actions": [
            {
                "issueId": "issue-1",
                "code": "UNASSIGNED_DESIGNATOR",
                "status": "blocked",
                "riskLevel": "refuse",
                "allowedActions": [],
                "primitiveIds": ["u1"],
                "reason": "Cannot infer a safe designator prefix",
            }
        ],
    }
    original_run_tool_json = repair.run_tool_json
    try:
        repair.run_tool_json = lambda command, **kwargs: (
            0,
            blocked_plan,
            "",
            "",
        )
        _, _, blocked_route, blocked_action = (
            repair.prepare_plan_for_repair(
                case_dir=case_dir,
                mutation_id="unassigned_designator",
                mutation_plan=repair.mutation.MutationPlan(
                    mutation_id="unassigned_designator",
                    description="test",
                    expected_codes=["UNASSIGNED_DESIGNATOR"],
                    metadata={"targetComponentId": "u1"},
                ),
                detect_document={
                    "ok": True,
                    "issues": [
                        {
                            "code": "UNASSIGNED_DESIGNATOR",
                            "primitiveIds": ["u1"],
                            "designator": "",
                        }
                    ],
                },
            )
        )
    finally:
        repair.run_tool_json = original_run_tool_json
    assert blocked_route["decision"] == "planner_blocked"
    assert isinstance(blocked_action, dict)
    assert blocked_action == {}

assert repair.issue_matches_mutation(
    {
        "code": "DUPLICATE_DESIGNATOR",
        "designator": "U2",
        "primitiveIds": ["u1", "u2"],
    },
    "duplicate_designator",
    {
        "sourceDesignator": "U2",
        "targetComponentId": "u1",
        "sourceComponentId": "u2",
    },
)

assert repair.issue_matches_mutation(
    {
        "code": "PIN_NO_NET_NO_NC",
        "designator": "U1",
        "primitiveIds": ["pin-u1-1"],
        "evidence": {"pinNumber": "1"},
    },
    "disconnect_connected_pin",
    {
        "designator": "U1",
        "pinNumber": "1",
        "pinId": "pin-u1-1",
    },
)

assert repair.issue_matches_mutation(
    {
        "code": "DANGLING_WIRE",
        "primitiveIds": ["wire-1"],
    },
    "inject_dangling_wire",
    {"wireId": "wire-1"},
)

plan = {
    "ok": True,
    "actions": [
        {"issueId": "a"},
        {"issueId": "b"},
    ],
}
one = repair.filtered_plan(plan, plan["actions"][1])
assert len(one["actions"]) == 1
assert one["actions"][0]["issueId"] == "b"

safe_run_source = (
    root / "src" / "safe_run.cpp"
).read_text(encoding="utf-8")
assert "keep_server" in safe_run_source
assert "--keep-server" in safe_run_source


def write_minimal_project(project_dir: Path) -> None:
    (project_dir / "sch" / "Main").mkdir(parents=True)
    index = {
        "name": "repair_demo",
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
    (project_dir / "repair_demo.eprj3").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    lines = [
        '{"type":"DOCHEAD","ticket":1}||{"docType":"SCH_PAGE","uuid":"sheet-uuid"}|',
        '{"type":"COMPONENT","ticket":2,"id":"u1"}||{"partId":"p1","x":100,"y":100,"attrs":{"DeviceName":"{\\"name\\":\\"IC\\"}"}}|',
        '{"type":"ATTR","ticket":3,"id":"a1"}||{"key":"Designator","value":"U1","parentId":"u1"}|',
        '{"type":"COMPONENT","ticket":4,"id":"u2"}||{"partId":"p2","x":200,"y":100,"attrs":{"DeviceName":"{\\"name\\":\\"IC\\"}"}}|',
        '{"type":"ATTR","ticket":5,"id":"a2"}||{"key":"Designator","value":"U2","parentId":"u2"}|',
    ]
    (project_dir / "sch" / "Main" / "P1.esch2").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )


with tempfile.TemporaryDirectory() as temp:
    workspace = Path(temp)
    project_dir = workspace / "project"
    write_minimal_project(project_dir)
    output_dir = workspace / "out"
    completed = subprocess.run(
        [
            sys.executable,
            str(script_path),
            str(project_dir),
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
        f"repair dry-run failed\n"
        f"stdout:\n{completed.stdout}\n"
        f"stderr:\n{completed.stderr}"
    )
    report = json.loads(
        (output_dir / "repair-report.json").read_text(
            encoding="utf-8"
        )
    )
    assert report["schemaVersion"] == "project-repair-evaluation-v1"
    assert report["mode"] == "dry-run"
    assert report["summary"]["mutationCount"] == 5
    assert report["summary"]["sourceUnchanged"] is True

print("repair evaluation contract tests passed")
