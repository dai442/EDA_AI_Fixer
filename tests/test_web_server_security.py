#!/usr/bin/env python3
import http.client
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "web" / "server.py"
SPEC = importlib.util.spec_from_file_location("web_server", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


ORIGINAL_RUN_FIX = MODULE.run_fix
CALLS = []


def fake_run_fix(arguments, runs_root, timeout=180):
    CALLS.append((list(arguments), runs_root))
    return {
        "ok": True,
        "exitCode": 0,
        "command": ["eda-fixer", "fix", *arguments],
        "stdout": '{"ok":true}',
        "stderr": "",
        "data": {"ok": True, "runId": "test-run"},
    }


MODULE.run_fix = fake_run_fix


def start_server(host, auth_token="", allowed_hosts=()):
    temp = tempfile.TemporaryDirectory()
    server = MODULE.ThreadingHTTPServer(
        ("127.0.0.1", 0), MODULE.Handler
    )
    MODULE.configure_server(
        server,
        host=host,
        runs_root=temp.name,
        auth_token=auth_token,
        allowed_hosts=allowed_hosts,
    )
    thread = threading.Thread(
        target=server.serve_forever,
        daemon=True,
    )
    thread.start()
    return server, thread, temp, server.server_address[1]


def request(port, method, path, headers=None, body=None):
    connection = http.client.HTTPConnection(
        "127.0.0.1", port, timeout=5
    )
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse()
    data = response.read()
    result = (
        response.status,
        {key.lower(): value for key, value in response.getheaders()},
        data,
    )
    connection.close()
    return result


def json_body(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def stop_server(server, thread, temp):
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
    temp.cleanup()


def test_timeout_configuration():
    names = (
        "EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS",
        "EDA_FIXER_WEB_COMMAND_TIMEOUT_SECONDS",
        "EDA_FIXER_CANCEL_GRACE_SECONDS",
    )
    previous = {name: os.environ.get(name) for name in names}
    try:
        for name in names:
            os.environ.pop(name, None)
        assert MODULE.subprocess_timeout_seconds() == 900
        assert MODULE.web_command_timeout_seconds() == 1020
        assert MODULE.web_cancel_grace_seconds() == 300

        os.environ["EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS"] = "120"
        assert MODULE.subprocess_timeout_seconds() == 120
        assert MODULE.web_command_timeout_seconds() == 240

        os.environ["EDA_FIXER_WEB_COMMAND_TIMEOUT_SECONDS"] = "700"
        os.environ["EDA_FIXER_CANCEL_GRACE_SECONDS"] = "45"
        assert MODULE.web_command_timeout_seconds() == 700
        assert MODULE.web_cancel_grace_seconds() == 45

        os.environ["EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS"] = "invalid"
        os.environ["EDA_FIXER_WEB_COMMAND_TIMEOUT_SECONDS"] = "5"
        os.environ["EDA_FIXER_CANCEL_GRACE_SECONDS"] = "100000"
        assert MODULE.subprocess_timeout_seconds() == 900
        assert MODULE.web_command_timeout_seconds() == 1020
        assert MODULE.web_cancel_grace_seconds() == 300
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def test_loopback_security():
    CALLS.clear()
    server, thread, temp, port = start_server("127.0.0.1")
    try:
        status, _, body = request(port, "GET", "/")
        assert status == 200
        assert b'name="eda-csrf-token"' in body

        status, _, body = request(port, "GET", "/studio")
        assert status == 200
        assert b'name="eda-csrf-token"' in body
        assert b"EDA Fixer Studio" in body

        status, _, body = request(port, "GET", "/studio/")
        assert status == 200
        assert b"EDA Fixer Studio" in body

        csrf = server.csrf_token
        csrf_headers = {"X-EDA-CSRF-Token": csrf}

        status, _, body = request(port, "GET", "/api/health")
        assert status == 200
        assert json.loads(body)["ok"] is True

        status, _, _ = request(
            port, "GET", "/api/status?runsRoot=/tmp/outside"
        )
        assert status == 403

        status, _, _ = request(
            port,
            "POST",
            "/api/studio-evidence",
            headers={"Content-Type": "application/json"},
            body=json_body({"project": temp.name}),
        )
        assert status == 403

        status, _, body = request(
            port,
            "POST",
            "/api/studio-evidence",
            headers={
                **csrf_headers,
                "Content-Type": "application/json",
            },
            body=json_body({"project": temp.name}),
        )
        assert status == 200
        studio_evidence = json.loads(body)
        assert studio_evidence["ok"] is True
        assert studio_evidence["available"] is False

        status, _, body = request(
            port,
            "POST",
            "/api/studio-evidence/capture",
            headers={
                **csrf_headers,
                "Content-Type": "application/json",
            },
            body=json_body({"project": temp.name}),
        )
        assert status == 400
        assert b"HIGH_LOW_VOLTAGE_CLEARANCE" in body

        status, _, _ = request(
            port,
            "GET",
            "/api/status?runsRoot=/tmp/outside",
            headers=csrf_headers,
        )
        assert status == 200
        assert CALLS[-1][1] == temp.name

        status, _, _ = request(
            port,
            "GET",
            "/api/status",
            headers={**csrf_headers, "Host": "evil.example"},
        )
        assert status == 403

        status, _, _ = request(
            port,
            "GET",
            "/api/status",
            headers={
                **csrf_headers,
                "Origin": "http://evil.example",
            },
        )
        assert status == 403

        status, _, _ = request(
            port,
            "GET",
            "/api/status",
            headers={
                **csrf_headers,
                "Sec-Fetch-Site": "cross-site",
            },
        )
        assert status == 403

        previous_call_count = len(CALLS)
        status, _, _ = request(
            port,
            "POST",
            "/api/plan",
            headers={
                **csrf_headers,
                "Content-Type": "text/plain",
            },
            body=json_body(
                {"project": temp.name, "runsRoot": "/tmp/outside"}
            ),
        )
        assert status == 400
        assert len(CALLS) == previous_call_count

        status, _, _ = request(
            port,
            "POST",
            "/api/plan",
            headers={
                **csrf_headers,
                "Content-Type": "application/json",
            },
            body=json_body(
                {"project": temp.name, "runsRoot": "/tmp/outside"}
            ),
        )
        assert status == 200
        assert CALLS[-1][1] == temp.name

        status, _, _ = request(
            port,
            "POST",
            "/api/plan",
            headers={
                **csrf_headers,
                "Content-Type": "application/json",
                "Content-Length": str(
                    MODULE.MAX_JSON_BODY_BYTES + 1
                ),
            },
            body=b"{}",
        )
        assert status == 400

        active = 0
        max_active = 0
        state_lock = threading.Lock()

        def slow_run_fix(arguments, runs_root, timeout=180):
            nonlocal active, max_active
            with state_lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.15)
            with state_lock:
                active -= 1
            return fake_run_fix(arguments, runs_root, timeout)

        MODULE.run_fix = slow_run_fix
        results = []

        def call_plan():
            results.append(
                request(
                    port,
                    "POST",
                    "/api/plan",
                    headers={
                        **csrf_headers,
                        "Content-Type": "application/json",
                    },
                    body=json_body({"project": temp.name}),
                )[0]
            )

        first = threading.Thread(target=call_plan)
        second = threading.Thread(target=call_plan)
        first.start()
        second.start()
        first.join(timeout=5)
        second.join(timeout=5)
        assert results == [200, 200]
        assert max_active == 1
    finally:
        MODULE.run_fix = fake_run_fix
        stop_server(server, thread, temp)


def test_remote_token_security():
    CALLS.clear()
    server, thread, temp, port = start_server(
        "0.0.0.0",
        auth_token="secret-token",
    )
    try:
        csrf = server.csrf_token
        csrf_headers = {"X-EDA-CSRF-Token": csrf}

        status, _, _ = request(port, "GET", "/")
        assert status == 401

        status, _, _ = request(port, "GET", "/studio")
        assert status == 401

        status, headers, _ = request(
            port, "GET", "/?token=secret-token"
        )
        assert status == 302
        assert headers["location"] == "/"
        cookie = headers["set-cookie"].split(";", 1)[0]
        assert cookie == "eda_web_auth=secret-token"

        status, headers, _ = request(
            port, "GET", "/studio?token=secret-token"
        )
        assert status == 302
        assert headers["location"] == "/studio"

        status, headers, _ = request(
            port,
            "GET",
            (
                "/studio?token=secret-token"
                "&project=%2Ftmp%2Fboard.epro2"
                "&autostart=1"
            ),
        )
        assert status == 302
        assert headers["location"] == (
            "/studio?project=%2Ftmp%2Fboard.epro2&autostart=1"
        )

        status, _, _ = request(port, "GET", "/api/health")
        assert status == 200

        status, _, _ = request(
            port, "GET", "/api/status", headers=csrf_headers
        )
        assert status == 401

        status, _, _ = request(
            port,
            "GET",
            "/api/status",
            headers={**csrf_headers, "Cookie": cookie},
        )
        assert status == 200

        status, _, _ = request(
            port,
            "GET",
            "/api/status",
            headers={
                **csrf_headers,
                "Authorization": "Bearer secret-token",
            },
        )
        assert status == 200

        status, _, _ = request(
            port,
            "GET",
            "/api/status",
            headers={
                **csrf_headers,
                "Authorization": "Bearer wrong-token",
            },
        )
        assert status == 401

        status, _, _ = request(
            port,
            "POST",
            "/api/plan",
            headers={
                **csrf_headers,
                "Authorization": "Bearer secret-token",
                "Content-Type": "application/json",
                "Host": "evil.example",
            },
            body=json_body({"project": temp.name}),
        )
        assert status == 403
    finally:
        stop_server(server, thread, temp)


try:
    test_timeout_configuration()
    test_loopback_security()
    test_remote_token_security()
finally:
    MODULE.run_fix = ORIGINAL_RUN_FIX

print("web server security tests passed")
