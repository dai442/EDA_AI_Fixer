#!/usr/bin/env python3
import http.client
import importlib.util
import sys
import tempfile
import threading
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SERVER_PATH = ROOT / "web" / "server.py"
SPEC = importlib.util.spec_from_file_location(
    "studio_academic_contract_server", SERVER_PATH
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def request(port, path, headers=None):
    connection = http.client.HTTPConnection(
        "127.0.0.1", port, timeout=5
    )
    connection.request("GET", path, headers=headers or {})
    response = connection.getresponse()
    data = response.read()
    status = response.status
    response_headers = {
        key.lower(): value for key, value in response.getheaders()
    }
    connection.close()
    return status, response_headers, data


def start_server(root, auth_token):
    server = MODULE.ThreadingHTTPServer(
        ("127.0.0.1", 0), MODULE.Handler
    )
    MODULE.configure_server(
        server,
        host="127.0.0.1",
        runs_root=str(root),
        auth_token=auth_token,
        allowed_hosts=(),
    )
    thread = threading.Thread(
        target=server.serve_forever, daemon=True
    )
    thread.start()
    return server, thread


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)

    server, thread = start_server(root, "")
    port = server.server_address[1]
    try:
        status, headers, body = request(
            port, "/studio-cover.svg"
        )
        assert status == 200
        assert headers.get("content-type", "").startswith(
            "image/svg+xml"
        )
        assert b"<svg" in body

        status, headers, body = request(
            port, "/studio-icon.svg"
        )
        assert status == 200
        assert headers.get("content-type", "").startswith(
            "image/svg+xml"
        )
        assert b"<svg" in body

        status, _, body = request(
            port, "/studio?demo=1&replayJob=job-1"
        )
        assert status == 200
        assert b"studio-cover.svg" in body
        assert b"studio-icon.svg" in body
        assert b"Deterministic Safety Verification" in body
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    server, thread = start_server(root, "secret-token")
    port = server.server_address[1]
    try:
        status, _, _ = request(port, "/studio-cover.svg")
        assert status == 401

        status, _, _ = request(port, "/studio-icon.svg")
        assert status == 401

        status, headers, _ = request(
            port,
            "/studio?token=secret-token&demo=1&replayJob=job-1",
        )
        assert status == 302
        location = headers.get("location", "")
        assert "demo=1" in location
        assert "replayJob=job-1" in location
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

print("studio academic contract tests passed")
