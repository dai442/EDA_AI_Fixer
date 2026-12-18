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
external_text = '{"name":"demo","revision":3}\n'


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


def write_tools(tools):
    write_executable(
        tools / "snapshot",
        '''#!/usr/bin/env python3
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
        tools / "fake-cli",
        '''#!/usr/bin/env python3
import json
print(json.dumps({"ok": True}))
''',
    )


def run_case(
    root,
    name,
    status,
    current_text,
    rollback_text=None,
    extra_transaction=None,
):
    case = root / name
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
    write_tools(tools)

    project_file = project / "demo.eprj3"
    project_file.write_text(baseline_text, encoding="utf-8")
    (snapshot / "demo.eprj3").write_text(
        baseline_text, encoding="utf-8"
    )
    pre_apply_fingerprint = fingerprint(project)

    rollback_fingerprint = ""
    if rollback_text is not None:
        project_file.write_text(rollback_text, encoding="utf-8")
        rollback_fingerprint = fingerprint(project)

    project_file.write_text(current_text, encoding="utf-8")
    plan = run_dir / "plan.json"
    plan.write_text(
        json.dumps({
            "ok": True,
            "actions": [{
                "code": "DEMO",
                "selectedAction": "set_property",
                "fingerprint": "fingerprint-1",
                "status": "approved",
            }],
        }),
        encoding="utf-8",
    )

    transaction = {
        "format": "EDA_AI_Fixer safe-run transaction v1",
        "status": status,
        "projectPath": str(project),
        "snapshotRoot": str(snapshot),
        "rescue": str(rescue),
        "plan": str(plan),
        "session": "test-session",
        "cli": str(tools / "fake-cli"),
        "keepServer": True,
        "preApplyFingerprint": pre_apply_fingerprint,
        "snapshotFingerprint": pre_apply_fingerprint,
        "startedAtUnix": 1,
        "updatedAtUnix": 1,
    }
    if rollback_fingerprint:
        transaction["rollbackFingerprint"] = rollback_fingerprint
    if extra_transaction:
        transaction.update(extra_transaction)

    transaction_path = run_dir / "transaction.json"
    transaction_path.write_text(
        json.dumps(transaction, indent=2) + "\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            str(safe_run),
            "--recover-transaction",
            str(transaction_path),
        ],
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    return {
        "result": result,
        "project": project,
        "project_file": project_file,
        "run_dir": run_dir,
        "rescue": rescue,
        "transaction_path": transaction_path,
    }


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)

    case = run_case(root, "verified", "verified", baseline_text)
    result = case["result"]
    assert result.returncode == 0, result.stderr or result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "already_terminal", payload
    assert payload["transactionStatus"] == "verified", payload
    second = subprocess.run(
        [
            str(case["run_dir"].parent / "tools" / "safe_run"),
            "--recover-transaction",
            str(case["transaction_path"]),
        ],
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert second.returncode == 0
    assert json.loads(second.stdout)["transactionStatus"] == "verified"

    case = run_case(root, "aborted", "applying", baseline_text)
    result = case["result"]
    assert result.returncode == 0, result.stderr or result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "aborted", payload
    transaction = json.loads(
        case["transaction_path"].read_text(encoding="utf-8")
    )
    assert transaction["status"] == "aborted", transaction
    assert transaction["recoveryVerified"] is True
    assert not case["rescue"].exists()

    case = run_case(root, "unknown_change", "applying", mutated_text)
    result = case["result"]
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "conflict", payload
    assert case["project_file"].read_text(encoding="utf-8") == mutated_text
    transaction = json.loads(
        case["transaction_path"].read_text(encoding="utf-8")
    )
    assert transaction["status"] == "conflict", transaction
    assert transaction["observedFingerprint"] == fingerprint(case["project"])
    assert not case["rescue"].exists()

    case = run_case(
        root,
        "resume_rollback",
        "rolling_back",
        mutated_text,
        rollback_text=mutated_text,
        extra_transaction={
            "lastFailure": {"stage": "drc_regression"},
        },
    )
    result = case["result"]
    assert result.returncode == 0, result.stderr or result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "rolled_back", payload
    assert payload["recoveryVerified"] is True, payload
    assert case["project_file"].read_text(encoding="utf-8") == baseline_text
    assert (case["rescue"] / "demo.eprj3").read_text(
        encoding="utf-8"
    ) == mutated_text
    transaction = json.loads(
        case["transaction_path"].read_text(encoding="utf-8")
    )
    assert transaction["status"] == "rolled_back", transaction
    assert (case["run_dir"] / "rollback.json").exists()

    case = run_case(
        root,
        "already_restored",
        "rolling_back",
        baseline_text,
        rollback_text=mutated_text,
    )
    result = case["result"]
    assert result.returncode == 0, result.stderr or result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "rolled_back", payload
    assert payload["recoverySource"] == "cold_start_already_restored"
    assert not case["rescue"].exists()

    case = run_case(
        root,
        "rollback_conflict",
        "rolling_back",
        external_text,
        rollback_text=mutated_text,
    )
    result = case["result"]
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "conflict", payload
    assert case["project_file"].read_text(encoding="utf-8") == external_text
    transaction = json.loads(
        case["transaction_path"].read_text(encoding="utf-8")
    )
    assert transaction["status"] == "conflict", transaction
    assert not case["rescue"].exists()

print("safe-run cold recovery tests passed")
