#!/usr/bin/env python3
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path


safe_run_source = Path(sys.argv[1]).resolve()
baseline_text = '{"name":"demo","revision":1}\n'
mutated_text = '{"name":"demo","revision":2}\n'


def write_executable(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def prepare_case(root, name):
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
        tools / "apply_plan",
        r'''#!/usr/bin/env python3
import json
import os
import sys
import time
from pathlib import Path

mode = os.environ.get("FAULT_APPLY_MODE", "crash")
invoked = os.environ.get("FAULT_INVOKED")
if invoked:
    Path(invoked).write_text("1", encoding="utf-8")

project = Path(sys.argv[sys.argv.index("--project-path") + 1])
project_file = project / "demo.eprj3"
project_file.write_text(
    '{"name":"demo","revision":2}\n', encoding="utf-8")

if mode == "hang":
    marker = Path(os.environ["FAULT_MARKER"])
    marker.write_text(str(os.getpid()), encoding="utf-8")
    time.sleep(60)
else:
    print(json.dumps({
        "ok": False,
        "error": "simulated EDA process crash after partial write",
    }))
    raise SystemExit(3)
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

    return {
        "case": case,
        "tools": tools,
        "project": project,
        "project_file": project_file,
        "snapshot": snapshot,
        "run_dir": run_dir,
        "rescue": rescue,
        "plan_path": plan_path,
    }


def safe_command(case):
    return [
        str(case["tools"] / "safe_run"),
        "--plan", str(case["plan_path"]),
        "--session", "test-session",
        "--project-id", "test-project",
        "--schematic", "Schematic1",
        "--page", "P1",
        "--project-path", str(case["project"]),
        "--snapshot-root", str(case["snapshot"]),
        "--rescue", str(case["rescue"]),
        "--apply",
        "--keep-server",
        "--cli", str(case["tools"] / "fake-cli"),
    ]


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)

    case = prepare_case(root, "apply_crash")
    env = os.environ.copy()
    env["FAULT_APPLY_MODE"] = "crash"
    env["FAULT_INVOKED"] = str(case["case"] / "apply.invoked")
    result = subprocess.run(
        safe_command(case),
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
        env=env,
    )
    assert result.returncode == 1, result.stderr or result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "rolled_back", payload
    assert payload["failure"]["stage"] == "apply_plan", payload
    assert case["project_file"].read_text(encoding="utf-8") == baseline_text
    assert (case["rescue"] / "demo.eprj3").read_text(
        encoding="utf-8"
    ) == mutated_text
    transaction = json.loads(
        (case["run_dir"] / "transaction.json").read_text(encoding="utf-8")
    )
    assert transaction["status"] == "rolled_back", transaction

    case = prepare_case(root, "sigkill")
    marker = case["case"] / "apply.pid"
    env = os.environ.copy()
    env["FAULT_APPLY_MODE"] = "hang"
    env["FAULT_MARKER"] = str(marker)
    env["FAULT_INVOKED"] = str(case["case"] / "apply.invoked")
    process = subprocess.Popen(
        safe_command(case),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    deadline = time.time() + 10
    while not marker.exists() and time.time() < deadline:
        if process.poll() is not None:
            break
        time.sleep(0.02)
    assert marker.exists(), "apply_plan did not reach the hang point"
    child_pid = int(marker.read_text(encoding="utf-8").strip())
    process.kill()
    process.wait(timeout=10)
    try:
        os.kill(
            child_pid,
            signal.SIGTERM if os.name == "nt" else signal.SIGKILL,
        )
    except OSError:
        pass
    time.sleep(0.2)
    try:
        process.communicate(timeout=3)
    except subprocess.TimeoutExpired:
        pass

    transaction_path = case["run_dir"] / "transaction.json"
    transaction = json.loads(
        transaction_path.read_text(encoding="utf-8")
    )
    assert transaction["status"] == "applying", transaction
    assert transaction["preApplyFingerprint"], transaction
    assert "postApplyFingerprint" not in transaction
    assert case["project_file"].read_text(encoding="utf-8") == mutated_text

    recovered = subprocess.run(
        [
            str(case["tools"] / "safe_run"),
            "--recover-transaction",
            str(transaction_path),
        ],
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert recovered.returncode == 1
    recovery_payload = json.loads(recovered.stdout)
    assert recovery_payload["status"] == "conflict", recovery_payload
    assert case["project_file"].read_text(encoding="utf-8") == mutated_text
    assert not case["rescue"].exists()
    transaction = json.loads(
        transaction_path.read_text(encoding="utf-8")
    )
    assert transaction["status"] == "conflict", transaction

    if os.name == "nt" or os.geteuid() != 0:
        case = prepare_case(root, "permission")
        transaction_target = case["run_dir"] / "transaction.json"
        env = os.environ.copy()
        env["FAULT_INVOKED"] = str(case["case"] / "apply.invoked")

        if os.name == "nt":
            env["EDA_FIXER_TEST_FAIL_TRANSACTION_WRITE"] = "1"
        else:
            case["run_dir"].chmod(0o555)

        try:
            result = subprocess.run(
                safe_command(case),
                text=True,
                capture_output=True,
                check=False,
                timeout=30,
                env=env,
            )
        finally:
            if os.name != "nt":
                case["run_dir"].chmod(0o755)

        assert result.returncode == 1, (
            result.returncode,
            result.stdout,
            result.stderr,
        )
        assert "Cannot persist transaction journal" in result.stderr, (
            result.returncode,
            result.stdout,
            result.stderr,
        )
        assert case["project_file"].read_text(
            encoding="utf-8"
        ) == baseline_text
        assert not (case["case"] / "apply.invoked").exists()
        assert not transaction_target.exists()

    try:
        import resource

        def limit_file_size():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))

        case = prepare_case(root, "file_limit")
        env = os.environ.copy()
        env["EDA_FIXER_PROJECT_LOCK_HELD"] = "1"
        env["FAULT_INVOKED"] = str(case["case"] / "apply.invoked")
        result = subprocess.run(
            safe_command(case),
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
            env=env,
            preexec_fn=limit_file_size,
        )
        assert result.returncode == 1, result.stderr or result.stdout
        assert "Cannot persist transaction journal" in result.stderr, (result.returncode, result.stdout, result.stderr)
        assert case["project_file"].read_text(
            encoding="utf-8"
        ) == baseline_text
        assert not (case["case"] / "apply.invoked").exists()
        assert not (case["run_dir"] / "transaction.json").exists()
    except (ImportError, AttributeError):
        pass

print("safe-run fault injection tests passed")
