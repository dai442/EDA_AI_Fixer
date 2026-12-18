#!/usr/bin/env python3
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

safe_run_source = Path(sys.argv[1]).resolve()
project_name = "demo.eprj3"
baseline_text = '{"name":"demo","revision":1}\n'


def write_executable(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    tools = root / "tools"
    project = root / "project"
    snapshot_root = root / "snapshot"
    run_dir = root / "run"
    rescue = root / "rescue"
    for directory in (tools, project, snapshot_root, run_dir):
        directory.mkdir(parents=True)

    safe_run = tools / "safe_run"
    shutil.copy2(safe_run_source, safe_run)
    safe_run.chmod(safe_run.stat().st_mode | stat.S_IXUSR)

    write_executable(
        tools / "snapshot",
        '''#!/usr/bin/env python3
import hashlib
import json
import shutil
import sys
from pathlib import Path

def options(values):
    result = {}
    index = 0
    while index < len(values):
        if values[index] == "--apply":
            result[values[index]] = True
            index += 1
        elif index + 1 < len(values):
            result[values[index]] = values[index + 1]
            index += 2
        else:
            index += 1
    return result

command = sys.argv[1]
opts = options(sys.argv[2:])
project = Path(opts["--project"])
root = Path(opts["--root"])
name = "demo.eprj3"
def fingerprint(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"|")
        digest.update(path.read_bytes())
        digest.update(b"|")
    return digest.hexdigest()


if command == "compare":
    current = project / name
    expected = root / name
    print(json.dumps({
        "ok": True,
        "identical": current.read_bytes() == expected.read_bytes(),
        "projectFingerprint": fingerprint(project),
        "snapshotFingerprint": fingerprint(root),
    }))
else:
    print(json.dumps({"ok": True}))
''',
    )

    write_executable(
        tools / "apply_plan",
        '''#!/usr/bin/env python3
import json
import os
from pathlib import Path

project_file = Path(os.environ["TEST_PROJECT_FILE"])
project_file.write_text('{"name":"demo","revision":2}\\n', encoding="utf-8")
print(json.dumps({
    "ok": True,
    "beforeDrc": [
        {
            "rule": "CHECKFLOATPIN",
            "type": "warn",
            "net": "",
            "primitives": [
                {"primitiveId": "pin-1", "sheet": "P1"},
                {"primitiveId": "pin-2", "sheet": "P1"},
            ],
        },
        {
            "rule": "OVERLAPPIN",
            "type": "fatalError",
            "net": "",
            "primitives": [
                {"primitiveId": "pin-1", "sheet": "P1"},
                {"primitiveId": "other-1", "sheet": "P1"},
            ],
        },
    ],
    "afterDrc": [
        {
            "rule": "CHECKFLOATPIN",
            "type": "warn",
            "net": "",
            "primitives": [
                {"primitiveId": "pin-2", "sheet": "P1"},
            ],
        },
        {
            "rule": "OVERLAPPIN",
            "type": "fatalError",
            "net": "",
            "primitives": [
                {"primitiveId": "pin-1", "sheet": "P1"},
                {"primitiveId": "other-1", "sheet": "P1"},
            ],
        },
    ],
    "pinStates": {"pin-1": True},
}))
''',
    )

    write_executable(
        tools / "context",
        '''#!/usr/bin/env python3
import json
print(json.dumps({
    "ok": True,
    "sessionId": "cold-session",
    "drcReady": True,
    "drc": [
        {
            "rule": "CHECKFLOATPIN",
            "type": "warn",
            "net": "",
            "primitives": [
                {"primitiveId": "pin-2", "sheet": "P1"},
            ],
        },
        {
            "rule": "OVERLAPPIN",
            "type": "fatalError",
            "net": "",
            "primitives": [
                {"primitiveId": "pin-1", "sheet": "P1"},
                {"primitiveId": "other-1", "sheet": "P1"},
            ],
        },
    ],
}))
''',
    )
    write_executable(
        tools / "fake-cli",
        '''#!/usr/bin/env python3
import json
print(json.dumps({"ok": True}))
''',
    )

    project_file = project / project_name
    project_file.write_text(baseline_text, encoding="utf-8")
    (snapshot_root / project_name).write_text(baseline_text, encoding="utf-8")

    action = {
        "issueId": "issue-1",
        "code": "PIN_NO_NET_NO_NC",
        "selectedAction": "set_no_connect",
        "primitiveIds": ["pin-1"],
        "fingerprint": "fingerprint-1",
        "targetNet": "",
        "property": "Value",
        "propertyValue": "10k",
        "status": "approved",
    }
    plan_path = run_dir / "plan.json"
    plan_path.write_text(
        json.dumps({"ok": True, "actions": [action]}),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["TEST_PROJECT_FILE"] = str(project_file)
    result = subprocess.run(
        [
            str(safe_run),
            "--plan", str(plan_path),
            "--session", "test-session",
            "--project-id", "test-project",
            "--schematic", "Schematic1",
            "--page", "P1",
            "--project-path", str(project),
            "--snapshot-root", str(snapshot_root),
            "--rescue", str(rescue),
            "--apply",
            "--cli", str(tools / "fake-cli"),
        ],
        text=True,
        capture_output=True,
        env=env,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, (
        f"unexpected return code {result.returncode}\\n"
        f"stdout:\\n{result.stdout}\\nstderr:\\n{result.stderr}"
    )
    payload = json.loads(result.stdout)
    assert payload["status"] == "applied_and_verified", payload
    regression = payload["drcRegression"]
    assert regression["introduced"] == [], regression
    assert len(regression["persisting"]) == 2, regression
    assert any(
        item.get("change") == "group_reduced"
        for item in regression["persisting"]
    ), regression
    assert payload["drcRegression"]["targetResolved"] is True, regression
    assert project_file.read_text(encoding="utf-8").endswith('revision":2}\n')
    assert not (run_dir / "rollback.json").exists()
    transaction = json.loads(
        (run_dir / "transaction.json").read_text(encoding="utf-8")
    )
    assert transaction["status"] == "verified", transaction
    assert transaction["preApplyFingerprint"], transaction
    assert transaction["postApplyFingerprint"], transaction
    assert transaction["postApplyFingerprint"] != transaction["preApplyFingerprint"]
    assert transaction["coldStartVerified"] is True
    assert transaction["coldDrcCount"] == 2
    assert payload["coldStartVerified"] is True
    assert payload["coldDrcCount"] == 2

print("safe-run grouped regression tests passed")
