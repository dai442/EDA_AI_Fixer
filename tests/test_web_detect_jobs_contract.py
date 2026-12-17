#!/usr/bin/env python3
import http.client
import importlib.util
import json
import os
import sys
import tempfile
import threading
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "web" / "server.py"
SPEC = importlib.util.spec_from_file_location("web_detect_jobs_server", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


source = SCRIPT.read_text(encoding="utf-8")
worker_source = (ROOT / "scripts" / "job_worker.py").read_text(encoding="utf-8")
for marker in (
    "/api/detect/jobs",
    "/api/detect/jobs/cancel",
    "def spawn_detect_worker(",
    "from job_store import JobStore",
):
    assert marker in source, marker
assert "ProjectLock(" in worker_source
assert 'mode="shared"' in worker_source
assert 'owner="detect-worker"' in worker_source


def start_server(temp_name, spawn_calls):
    server = MODULE.ThreadingHTTPServer(
        ("127.0.0.1", 0),
        MODULE.Handler,
    )
    MODULE.configure_server(
        server,
        host="127.0.0.1",
        runs_root=temp_name,
        auth_token="",
        allowed_hosts=(),
    )
    original_spawn = MODULE.spawn_detect_worker

    def fake_spawn(jobs_root):
        spawn_calls.append(str(jobs_root))
        return 4242

    MODULE.spawn_detect_worker = fake_spawn
    thread = threading.Thread(
        target=server.serve_forever,
        daemon=True,
    )
    thread.start()
    return server, thread, original_spawn


def request(port, method, path, headers=None, body=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse()
    data = response.read()
    status = response.status
    connection.close()
    return status, data


def headers_for(server, extra=None):
    result = {
        "Content-Type": "application/json",
        "X-EDA-CSRF-Token": server.csrf_token,
    }
    if extra:
        result.update(extra)
    return result


with tempfile.TemporaryDirectory() as temp_dir:
    spawn_calls = []
    server, thread, original_spawn = start_server(temp_dir, spawn_calls)
    port = server.server_address[1]
    try:
        project = Path(temp_dir) / "board.epro2"
        project.write_bytes(b"board")
        headers = headers_for(server)

        status, body = request(
            port,
            "POST",
            "/api/detect/jobs",
            headers=headers,
            body=json.dumps({
                "project": str(project),
                "schematic": "Schematic1",
                "page": "P1",
            }).encode("utf-8"),
        )
        assert status == 200, body
        first = json.loads(body)
        assert first["ok"] is True
        assert first["workerPid"] == 4242
        first_id = first["jobId"]
        assert spawn_calls

        jobs_root = Path(temp_dir) / ".jobs"
        store = MODULE.JobStore(jobs_root)
        assert store.get(first_id)["status"] == "queued"

        status, body = request(
            port,
            "GET",
            "/api/detect/jobs?jobId=" + first_id,
            headers=headers,
        )
        assert status == 200
        assert json.loads(body)["job"]["status"] == "queued"

        status, body = request(
            port,
            "POST",
            "/api/detect/jobs/cancel",
            headers=headers,
            body=json.dumps({"jobId": first_id}).encode("utf-8"),
        )
        assert status == 200
        assert json.loads(body)["job"]["status"] == "cancelled"

        status, body = request(
            port,
            "POST",
            "/api/detect/jobs",
            headers=headers,
            body=json.dumps({"project": str(project)}).encode("utf-8"),
        )
        assert status == 200
        second_id = json.loads(body)["jobId"]
        claimed = store.claim_next("detect", worker_pid=os.getpid())
        assert claimed["id"] == second_id
        store.update_progress(
            second_id,
            "detecting-pcb",
            0.5,
            "PCB 1 complete",
            {"pcbIndex": 0},
        )
        store.complete(second_id, {"ok": True, "issues": []})

        status, body = request(
            port,
            "GET",
            "/api/detect/jobs?jobId=" + second_id,
            headers=headers,
        )
        assert status == 200
        completed = json.loads(body)["job"]
        assert completed["status"] == "succeeded"
        assert completed["progress"] == 1.0
        assert completed["result"]["ok"] is True

        status, _ = request(
            port,
            "GET",
            "/api/detect/jobs?jobId=missing",
            headers=headers,
        )
        assert status == 404
    finally:
        MODULE.spawn_detect_worker = original_spawn
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

print("web detect jobs contract tests passed")
