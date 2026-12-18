#!/usr/bin/env python3
import hashlib
import json
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


fix_source = Path(sys.argv[1]).resolve()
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


def prepare_case(root, name, current_text, transaction_status="verified"):
    case = root / name
    tools = case / "tools"
    project = case / "project"
    runs_root = case / "runs"
    run_dir = runs_root / "run-001"
    snapshot = run_dir / "snapshot"
    for directory in (tools, project, snapshot):
        directory.mkdir(parents=True)

    fix_binary = tools / "fix"
    shutil.copy2(fix_source, fix_binary)
    fix_binary.chmod(fix_binary.stat().st_mode | stat.S_IXUSR)
    write_tools(tools)

    project_file = project / "demo.eprj3"
    project_file.write_text(baseline_text, encoding="utf-8")
    (snapshot / "demo.eprj3").write_text(
        baseline_text, encoding="utf-8"
    )
    (snapshot / ".eda_fixer_snapshot.json").write_text(
        "{}\n", encoding="utf-8"
    )
    pre_fingerprint = fingerprint(project)

    project_file.write_text(mutated_text, encoding="utf-8")
    post_fingerprint = fingerprint(project)
    project_file.write_text(current_text, encoding="utf-8")

    state = {
        "runId": "run-001",
        "projectRoot": str(project),
        "sessionId": "test-session",
        "status": "applied_and_verified",
    }
    (run_dir / "run-state.json").write_text(
        json.dumps(state, indent=2) + "\n",
        encoding="utf-8",
    )
    plan = run_dir / "plan.json"
    plan.write_text(
        json.dumps({"ok": True, "actions": []}),
        encoding="utf-8",
    )

    transaction = {
        "format": "EDA_AI_Fixer safe-run transaction v1",
        "status": transaction_status,
        "projectPath": str(project),
        "snapshotRoot": str(snapshot),
        "rescue": str(case / "transaction-rescue"),
        "plan": str(plan),
        "session": "test-session",
        "cli": str(tools / "fake-cli"),
        "keepServer": True,
        "preApplyFingerprint": pre_fingerprint,
        "snapshotFingerprint": pre_fingerprint,
        "postApplyFingerprint": post_fingerprint,
    }
    (run_dir / "transaction.json").write_text(
        json.dumps(transaction, indent=2) + "\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            str(fix_binary),
            "--rollback",
            "run-001",
            "--runs-root",
            str(runs_root),
            "--cli",
            str(tools / "fake-cli"),
        ],
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    return {
        "case": case,
        "result": result,
        "project": project,
        "project_file": project_file,
        "run_dir": run_dir,
    }


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)

    success = prepare_case(root, "success", mutated_text)
    result = success["result"]
    assert result.returncode == 0, result.stderr or result.stdout
    payload = json.loads(result.stdout)
    assert payload["command"] == "rollback", payload
    assert payload["transactionGuard"] is True, payload
    assert payload["expectedRollbackFingerprint"]
    assert payload["restoredFingerprint"]
    assert success["project_file"].read_text(encoding="utf-8") == baseline_text
    transaction = json.loads(
        (success["run_dir"] / "transaction.json").read_text(
            encoding="utf-8"
        )
    )
    assert transaction["status"] == "rolled_back", transaction
    assert transaction["rollbackSource"] == "fix:rollback"
    assert transaction["recoveryVerified"] is True
    assert (success["run_dir"] / "rollback.json").exists()
    rescue_dirs = list(success["case"].glob("project-rollback-*"))
    assert len(rescue_dirs) == 1, rescue_dirs
    assert (rescue_dirs[0] / "demo.eprj3").read_text(
        encoding="utf-8"
    ) == mutated_text

    conflict = prepare_case(root, "conflict", external_text)
    result = conflict["result"]
    assert result.returncode != 0
    assert "changed after the verified repair" in result.stderr
    assert conflict["project_file"].read_text(
        encoding="utf-8"
    ) == external_text
    transaction = json.loads(
        (conflict["run_dir"] / "transaction.json").read_text(
            encoding="utf-8"
        )
    )
    assert transaction["status"] == "verified", transaction
    assert not (conflict["run_dir"] / "rollback.json").exists()
    assert list(conflict["case"].glob("project-rollback-*")) == []

    pending = prepare_case(
        root, "pending", mutated_text, transaction_status="applying"
    )
    result = pending["result"]
    assert result.returncode != 0
    assert "Transaction is unfinished" in result.stderr
    assert "safe-run --recover-transaction" in result.stderr
    assert pending["project_file"].read_text(
        encoding="utf-8"
    ) == mutated_text
    assert not (pending["run_dir"] / "rollback.json").exists()

print("fix rollback guard tests passed")
