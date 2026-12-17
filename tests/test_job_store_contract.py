#!/usr/bin/env python3
import importlib.util
import sys
import tempfile
import threading
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "job_store.py"
SPEC = importlib.util.spec_from_file_location("job_store", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


with tempfile.TemporaryDirectory() as temp_dir:
    root = Path(temp_dir) / "jobs"
    store = MODULE.JobStore(root)

    first = store.enqueue("detect", {"project": "/tmp/a.epro2"})
    assert store.get(first)["status"] == "queued"
    cancelled = store.request_cancel(first)
    assert cancelled["status"] == "cancelled"
    assert store.claim_next("detect") is None

    second = store.enqueue("detect", {"project": "/tmp/b.epro2"}, max_attempts=2)
    claimed = store.claim_next("detect")
    assert claimed["id"] == second
    assert claimed["status"] == "running"
    assert claimed["attempt"] == 1
    store.update_progress(
        second,
        "pcb-1",
        0.4,
        "PCB 1 complete",
        {"pcbIndex": 0},
    )
    updated = store.get(second)
    assert updated["phase"] == "pcb-1"
    assert abs(updated["progress"] - 0.4) < 1e-9
    assert len(updated["events"]) >= 3
    assert updated["events"][-1]["data"] == {"pcbIndex": 0}

    cancel_requested = store.request_cancel(second)
    assert cancel_requested["status"] == "running"
    assert cancel_requested["cancel_requested"] is True

    store.complete(second, {"ok": True})
    finished = store.get(second)
    assert finished["status"] == "succeeded"
    assert finished["progress"] == 1.0
    assert finished["result"] == {"ok": True}

    reopened = MODULE.JobStore(root)
    assert reopened.get(second)["status"] == "succeeded"
    assert reopened.list_jobs(limit=10)[0]["id"] == second

    concurrency_jobs = [
        store.enqueue("detect", {"index": index})
        for index in range(2)
    ]
    claimed_ids = []
    lock = threading.Lock()

    def claim_worker():
        job = store.claim_next("detect")
        with lock:
            claimed_ids.append(job["id"] if job else None)

    threads = [threading.Thread(target=claim_worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert sorted(claimed_ids) == sorted(concurrency_jobs)

    orphan = store.enqueue("detect", {"orphan": True}, max_attempts=2)
    killed = store.claim_next("detect", worker_pid=99999999)
    assert killed["id"] == orphan
    recovered = store.recover_orphaned(requeue_kinds={"detect"})
    assert orphan in recovered
    requeued = store.get(orphan)
    assert requeued["status"] == "queued"
    assert requeued["attempt"] == 1

    terminal_orphan = store.enqueue("fix", {"orphan": True}, max_attempts=2)
    killed = store.claim_next("fix", worker_pid=99999999)
    assert killed["id"] == terminal_orphan
    store.recover_orphaned(requeue_kinds={"detect"})
    failed = store.get(terminal_orphan)
    assert failed["status"] == "failed"
    assert failed["phase"] == "orphaned"
    assert failed["error"] == "worker disappeared"

print("job store contract tests passed")
