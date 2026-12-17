#!/usr/bin/env python3
import importlib.util
import json
import sys
import tempfile
import threading
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


STORE = load_module("job_store", ROOT / "scripts" / "job_store.py")
WORKER = load_module("job_worker", ROOT / "scripts" / "job_worker.py")


SUCCESS_SCRIPT = r'''
import json
import sys
import time

print("[detect-all] \u6b63\u5728\u68c0\u6d4b\u7b2c 1 \u5757 PCB...",
      file=sys.stderr, flush=True)
time.sleep(0.05)
print("[detect-all] \u7b2c 1 \u5757 PCB \u5b8c\u6210\uff0c\u5171 2 \u5757",
      file=sys.stderr, flush=True)
print("[detect-all] \u6b63\u5728\u68c0\u6d4b\u7b2c 2/2 \u5757 PCB...",
      file=sys.stderr, flush=True)
time.sleep(0.05)
print("[detect-all] \u7b2c 2 \u5757 PCB \u5b8c\u6210\uff0c\u5171 2 \u5757",
      file=sys.stderr, flush=True)
print("[detect-all] \u6b63\u5728\u5408\u5e76\u68c0\u6d4b\u7ed3\u679c...",
      file=sys.stderr, flush=True)
print(json.dumps({
    "ok": True,
    "issues": [],
    "pcb": {"pcbTotal": 2},
}))
'''

FAILURE_SCRIPT = r'''
import sys
print("fake failure detail", file=sys.stderr, flush=True)
raise SystemExit(1)
'''

SLOW_SCRIPT = r'''
import sys
import time
print("[detect-all] starting slow detection", file=sys.stderr, flush=True)
time.sleep(8)
print('{"ok": true}')
'''


with tempfile.TemporaryDirectory() as temp_dir:
    root = Path(temp_dir)
    project = root / "board.epro2"
    project.write_bytes(b"board")

    success_script = root / "fake_success.py"
    failure_script = root / "fake_failure.py"
    slow_script = root / "fake_slow.py"
    success_script.write_text(SUCCESS_SCRIPT, encoding="utf-8")
    failure_script.write_text(FAILURE_SCRIPT, encoding="utf-8")
    slow_script.write_text(SLOW_SCRIPT, encoding="utf-8")

    store = STORE.JobStore(root / "jobs")

    success_id = store.enqueue("detect", {"project": str(project)})
    success_job = store.claim_next("detect")
    WORKER.run_detect_job(
        store,
        success_job,
        detect_script=success_script,
    )
    success = store.get(success_id)
    assert success["status"] == "succeeded"
    assert success["progress"] == 1.0
    assert success["result"]["pcb"]["pcbTotal"] == 2
    phases = [event["phase"] for event in success["events"]]
    assert "detecting-pcb" in phases
    assert "merging" in phases
    assert phases[-1] == "completed"
    progress_values = [
        event["progress"] for event in success["events"]
    ]
    assert all(
        later >= earlier
        for earlier, later in zip(
            progress_values,
            progress_values[1:],
        )
    )

    failure_id = store.enqueue("detect", {"project": str(project)})
    failure_job = store.claim_next("detect")
    WORKER.run_detect_job(
        store,
        failure_job,
        detect_script=failure_script,
    )
    failure = store.get(failure_id)
    assert failure["status"] == "failed"
    assert "fake failure detail" in failure["error"]

    cancel_id = store.enqueue("detect", {"project": str(project)})
    cancel_job = store.claim_next("detect")
    errors = []

    def run_cancel_case():
        try:
            WORKER.run_detect_job(
                store,
                cancel_job,
                detect_script=slow_script,
                cancel_grace=1.0,
            )
        except Exception as error:
            errors.append(error)

    thread = threading.Thread(target=run_cancel_case)
    thread.start()
    time.sleep(0.4)
    store.request_cancel(cancel_id)
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert not errors
    cancelled = store.get(cancel_id)
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancel_requested"] is True

print("job worker contract tests passed")
