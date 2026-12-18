#!/usr/bin/env python3
import hashlib
import json
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


safe_run_source = Path(sys.argv[1]).resolve()
baseline_text = '{"name":"demo","revision":1}\n'
mutated_text = '{"name":"demo","revision":2}\n'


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


def write_executable(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


with tempfile.TemporaryDirectory() as temp:
    case = Path(temp)
    tools = case / "tools"
    project = case / "project"
    snapshot = case / "snapshot"
    run_dir = case / "run"
    rescue = case / "rescue"
    for directory in (tools, project, snapshot, run_dir):
        directory.mkdir(parents=True)

    safe_run = tools / "safe_run"
    shutil.copy2(safe_run_source, safe_run)
    safe_run.chmod(safe_run.stat().st_mode | stat.S_IXUSR)

    write_executable(
        tools / "snapshot",
        r'''#!/usr/bin/env python3
import hashlib
import json
import shutil
import sys
from pathlib import Path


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

if command == "compare":
    current = project / name
    expected = root / name
    print(json.dumps({
        "ok": True,
        "identical": current.exists() and expected.exists()
            and current.read_bytes() == expected.read_bytes(),
        "projectFingerprint": fingerprint(project),
        "snapshotFingerprint": fingerprint(root),
    }))
    raise SystemExit(0)

if command == "restore":
    expected_fp = opts.get("--expect-fingerprint")
    if expected_fp and fingerprint(project) != expected_fp:
        print(
            "Project fingerprint does not match expected value; "
            "restore refused",
            file=sys.stderr,
        )
        raise SystemExit(1)
    rescue = Path(opts["--rescue"])
    rescue.mkdir(parents=True, exist_ok=True)
    shutil.copy2(project / name, rescue / name)
    shutil.copy2(root / name, project / name)
    print(json.dumps({"ok": True}))
    raise SystemExit(0)

print(json.dumps({"ok": False, "error": "unsupported command"}))
raise SystemExit(2)
''',
    )

    write_executable(
        tools / "context",
        r'''#!/usr/bin/env python3
import json
print(json.dumps({
    "ok": True,
    "sessionId": "cold-session",
    "drcReady": True,
    "drc": [{
        "rule": "UNEXPECTED_COLD_RULE",
        "type": "warn",
        "net": "",
        "primitives": [
            {"primitiveId": "opened-1", "sheet": "P1"},
        ],
    }],
}))
''',
    )

    write_executable(
        tools / "apply_plan",
        r'''#!/usr/bin/env python3
import json
import sys
from pathlib import Path

project = Path(sys.argv[sys.argv.index("--project-path") + 1])
if project.is_dir():
    project_file = project / "demo.eprj3"
else:
    project_file = project / "demo.eprj3"
project_file.write_text('{"name":"demo","revision":2}\n', encoding="utf-8")
print(json.dumps({
    "ok": True,
    "beforeDrc": [],
    "afterDrc": [],
    "propertyStates": {
        "issue-1": {"value": "10k"},
    },
}))
''',
    )

    write_executable(
        tools / "fake-cli",
        r'''#!/usr/bin/env python3
import json
print(json.dumps({"ok": True}))
''',
    )

    project_file = project / "demo.eprj3"
    project_file.write_text(baseline_text, encoding="utf-8")
    (snapshot / "demo.eprj3").write_text(
        baseline_text, encoding="utf-8"
    )

    plan_path = run_dir / "plan.json"
    plan_path.write_text(
        json.dumps({
            "ok": True,
            "actions": [{
                "issueId": "issue-1",
                "code": "MISSING_VALUE",
                "selectedAction": "set_property",
                "fingerprint": "fingerprint-1",
                "targetNet": "",
                "property": "Value",
                "propertyValue": "10k",
                "status": "approved",
            }],
        }),
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            str(safe_run),
            "--plan", str(plan_path),
            "--session", "test-session",
            "--project-id", "test-project",
            "--schematic", "Schematic1",
            "--page", "P1",
            "--project-path", str(project),
            "--snapshot-root", str(snapshot),
            "--rescue", str(rescue),
            "--apply",
            "--keep-server",
            "--cli", str(tools / "fake-cli"),
        ],
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 1, result.stderr or result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "rolled_back", payload
    assert payload["recoveryVerified"] is True, payload
    assert payload["failure"]["stage"] == "cold_drc_mismatch", payload
    assert payload["failure"]["unexpected"], payload
    assert project_file.read_text(encoding="utf-8") == baseline_text
    assert (rescue / "demo.eprj3").read_text(
        encoding="utf-8"
    ) == mutated_text

    transaction = json.loads(
        (run_dir / "transaction.json").read_text(encoding="utf-8")
    )
    assert transaction["status"] == "rolled_back", transaction
    assert transaction["recoveryVerified"] is True
    assert transaction["lastFailure"]["stage"] == "cold_drc_mismatch"
    assert not transaction.get("coldStartVerified", False)
    assert (run_dir / "rollback.json").exists()

print("safe-run cold-start verification failure tests passed")
