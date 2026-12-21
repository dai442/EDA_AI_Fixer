#!/usr/bin/env python3
import json
import os
import signal
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

safe_run_source = Path(sys.argv[1]).resolve()
project_file_name = "demo.eprj3"
baseline_text = '{"name":"demo","revision":1}\n'


def write_executable(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def parse_options(arguments):
    options = {}
    index = 0
    while index < len(arguments):
        value = arguments[index]
        if value in {"--apply"}:
            options[value] = True
            index += 1
            continue
        if value.startswith("--") and index + 1 < len(arguments):
            options[value] = arguments[index + 1]
            index += 2
            continue
        index += 1
    return options


def run_case(root, mode):
    case = root / mode
    tools = case / "tools"
    project = case / "project"
    snapshot_root = case / "snapshot"
    run_dir = case / "run"
    rescue = case / "rescue"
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
import os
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
        "identical": current.exists() and expected.exists()
            and current.read_bytes() == expected.read_bytes(),
        "projectFingerprint": fingerprint(project),
        "snapshotFingerprint": fingerprint(root),
    }))
    if (
        os.environ.get("SIMULATE_EXTERNAL_CHANGE_AFTER_COMPARE") == "1"
        and current.exists()
        and '"revision":2' in current.read_text(encoding="utf-8")
    ):
        current.write_text(
            '{"name":"demo","revision":3}\\n', encoding="utf-8")
    raise SystemExit(0)

if command == "restore":
    expected_fingerprint = opts.get("--expect-fingerprint")
    if expected_fingerprint and fingerprint(project) != expected_fingerprint:
        print(
            "Project fingerprint does not match expected value; "
            "restore refused",
            file=sys.stderr,
        )
        raise SystemExit(1)
    rescue = Path(opts["--rescue"])
    rescue.mkdir(parents=True, exist_ok=True)
    current = project / name
    expected = root / name
    if current.exists():
        shutil.copy2(current, rescue / name)
    shutil.copy2(expected, current)
    print(json.dumps({"ok": True, "restoredFrom": str(expected)}))
    raise SystemExit(0)

print(json.dumps({"ok": False, "error": "unknown snapshot command"}))
raise SystemExit(2)
''',
    )

    write_executable(
        tools / "apply_plan",
        '''#!/usr/bin/env python3
import json
import os
import sys
import time
from pathlib import Path

mode = os.environ.get("APPLY_PLAN_TEST_MODE", "regression")
project = Path(sys.argv[sys.argv.index("--plan") + 1]).parent.parent / "project"
project_file = project / "demo.eprj3"

if mode == "failure":
    print(json.dumps({"ok": False, "error": "forced apply failure"}))
    raise SystemExit(3)

project_file.write_text('{"name":"demo","revision":2}\\n', encoding="utf-8")
if mode == "signal":
    (project / "apply-started").write_text("1", encoding="utf-8")
    time.sleep(60)
    (project / "apply-finished").write_text("1", encoding="utf-8")
print(json.dumps({
    "ok": True,
    "beforeDrc": [],
    "afterDrc": [{
        "rule": "INTRODUCED_RULE",
        "message": "introduced by integration test",
        "net": "SIG",
        "primitives": [{"primitiveId": "primitive-2", "sheet": "P1"}],
    }],
    "propertyStates": {
        "issue-1": {"value": "10k"}
    },
}))
''',
    )

    write_executable(
        tools / "fake-eda-cli",
        '''#!/usr/bin/env python3
import json
print(json.dumps({"ok": True}))
''',
    )

    (project / project_file_name).write_text(baseline_text, encoding="utf-8")
    (snapshot_root / project_file_name).write_text(baseline_text, encoding="utf-8")

    action = {
        "issueId": "issue-1",
        "code": "MISSING_VALUE",
        "selectedAction": "set_property",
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
    env["APPLY_PLAN_TEST_MODE"] = mode
    command = [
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
        "--cli", str(tools / "fake-eda-cli"),
    ]
    if mode == "conflict":
        env["SIMULATE_EXTERNAL_CHANGE_AFTER_COMPARE"] = "1"

    if mode == "signal":
        popen_options = {}
        if os.name == "nt":
            popen_options["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP
            )
        process = subprocess.Popen(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            **popen_options,
        )
        marker = project / "apply-started"
        deadline = time.time() + 10
        while not marker.exists() and time.time() < deadline:
            if process.poll() is not None:
                break
            time.sleep(0.02)
        if not marker.exists():
            process.kill()
            stdout, stderr = process.communicate(timeout=5)
            raise AssertionError(
                "signal: apply_plan did not start\n"
                f"stdout:\n{stdout}\nstderr:\n{stderr}"
            )
        if os.name == "nt":
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            process.send_signal(signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=30)
        result = subprocess.CompletedProcess(
            command, process.returncode, stdout, stderr
        )
    else:
        result = subprocess.run(
            command,
            text=True,
            capture_output=True,
            check=False,
            env=env,
            timeout=30,
        )

    assert result.returncode == 1, (
        f"{mode}: unexpected return code {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )

    if mode == "conflict":
        assert "automatic rollback refused" in result.stderr.lower()
        assert (project / project_file_name).read_text(
            encoding="utf-8"
        ) == '{"name":"demo","revision":3}\n'
        assert not rescue.exists()
        transaction = json.loads(
            (run_dir / "transaction.json").read_text(encoding="utf-8")
        )
        assert transaction["status"] == "conflict", transaction
        assert transaction["observedFingerprint"], transaction
        assert len(transaction["observedFingerprint"]) == 64
        assert transaction["observedFingerprint"] != transaction["postApplyFingerprint"]
        assert transaction["expectedRollbackFingerprint"] == transaction["postApplyFingerprint"]
        return

    payload = json.loads(result.stdout)
    assert payload["status"] == "rolled_back", payload
    assert payload["recoveryVerified"] is True, payload
    assert payload["rollbackArtifact"] == "rollback.json", payload
    assert (
        project / project_file_name
    ).read_text(encoding="utf-8") == baseline_text

    expected_stage = {
        "regression": "drc_regression",
        "failure": "apply_plan",
        "signal": "interrupted",
    }[mode]
    assert payload["failure"]["stage"] == expected_stage, payload

    state = json.loads((run_dir / "run-state.json").read_text(encoding="utf-8"))
    assert state["status"] == "rolled_back", state
    assert state["recoveryVerified"] is True, state
    assert state["rollbackArtifact"] == "rollback.json", state

    transaction = json.loads(
        (run_dir / "transaction.json").read_text(encoding="utf-8")
    )
    assert transaction["status"] == "rolled_back", transaction
    assert transaction["recoveryVerified"] is True, transaction
    assert transaction["preApplyFingerprint"], transaction
    assert transaction["rollbackFingerprint"], transaction
    assert transaction["postRollbackFingerprint"], transaction

    rollback = json.loads((run_dir / "rollback.json").read_text(encoding="utf-8"))
    assert rollback["status"] == "rolled_back", rollback
    assert rollback["expectedRollbackFingerprint"] == transaction["rollbackFingerprint"]
    assert rollback["transactionJournalUpdated"] is True, rollback
    assert rollback["recoveryVerified"] is True, rollback
    assert rollback["failure"]["stage"] == expected_stage, rollback
    if mode == "regression":
        assert rollback["failure"]["introduced"], rollback
    if mode == "signal":
        assert not (project / "apply-finished").exists(), (
            "signal: interrupted apply_plan was allowed to finish"
        )


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    run_case(root, "regression")
    run_case(root, "failure")
    run_case(root, "signal")
    run_case(root, "conflict")

print("safe-run rollback integration tests passed")
