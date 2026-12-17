#!/usr/bin/env python3
from __future__ import annotations

import argparse
import http.client
import json
import re
import sys
import time

CSRF_RE = re.compile(
    rb'<meta name="eda-csrf-token" content="([^"]+)">'
)
TERMINAL = {"succeeded", "failed", "cancelled"}
REQUIRED_PHASES = (
    "queued",
    "starting",
    "detecting-pcb",
    "merging",
    "completed",
)


def request(host, port, method, path, body=None, headers=None):
    connection = http.client.HTTPConnection(host, port, timeout=60)
    try:
        connection.request(
            method,
            path,
            body=body,
            headers=headers or {},
        )
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def decode_json(body, label):
    try:
        return json.loads(body.decode("utf-8"))
    except Exception as error:
        raise SystemExit(
            f"{label} returned invalid JSON: {error}: {body[:300]!r}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify the real asynchronous detect job API."
    )
    parser.add_argument("--project", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--schematic", default="")
    parser.add_argument("--page", default="")
    parser.add_argument("--skip-drc", action="store_true")
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--poll-interval", type=float, default=2.0)
    args = parser.parse_args()

    try:
        status, page = request(args.host, args.port, "GET", "/studio")
    except OSError as error:
        print(f"cannot connect to web server: {error}", file=sys.stderr)
        return 1
    if status != 200:
        print(f"GET /studio failed: HTTP {status}", file=sys.stderr)
        return 1

    match = CSRF_RE.search(page)
    if match is None:
        print("CSRF meta token was not found", file=sys.stderr)
        return 1

    headers = {
        "Content-Type": "application/json",
        "X-EDA-CSRF-Token": match.group(1).decode("ascii"),
    }
    payload = {
        "project": args.project,
        "schematic": args.schematic,
        "page": args.page,
        "skipDrc": bool(args.skip_drc),
    }

    status, body = request(
        args.host,
        args.port,
        "POST",
        "/api/detect/jobs",
        json.dumps(payload).encode("utf-8"),
        headers,
    )
    if status != 200:
        print(
            f"POST /api/detect/jobs failed: HTTP {status} {body[:500]!r}",
            file=sys.stderr,
        )
        return 1

    accepted = decode_json(body, "POST /api/detect/jobs")
    job_id = str(accepted.get("jobId") or "")
    if not accepted.get("ok") or not job_id:
        print(f"invalid enqueue response: {accepted}", file=sys.stderr)
        return 1

    print(
        f"jobId={job_id} workerPid={accepted.get('workerPid')}",
        flush=True,
    )

    started_at = time.monotonic()
    deadline = started_at + max(1.0, args.timeout)
    last_snapshot = None
    last_print_at = 0.0
    final_job = None
    observed_phases = []

    while time.monotonic() < deadline:
        try:
            status, body = request(
                args.host,
                args.port,
                "GET",
                "/api/detect/jobs?jobId=" + job_id,
                headers=headers,
            )
        except OSError as error:
            print(f"job query failed: {error}", file=sys.stderr)
            return 1
        if status != 200:
            print(
                f"job query failed: HTTP {status} {body[:500]!r}",
                file=sys.stderr,
            )
            return 1

        envelope = decode_json(body, "GET /api/detect/jobs")
        job = envelope.get("job")
        if not isinstance(job, dict):
            print(f"invalid job response: {envelope}", file=sys.stderr)
            return 1

        phase = str(job.get("phase") or "")
        status_text = str(job.get("status") or "")
        progress = max(
            0.0,
            min(1.0, float(job.get("progress") or 0.0)),
        )
        now = time.monotonic()
        elapsed = int(now - started_at)
        snapshot = (
            status_text,
            phase,
            round(progress, 4),
            str(job.get("message") or ""),
        )
        if phase and (not observed_phases or observed_phases[-1] != phase):
            observed_phases.append(phase)

        if snapshot != last_snapshot or now - last_print_at >= 15:
            print(
                f"[{elapsed:04d}s] status={status_text} "
                f"phase={phase} progress={progress * 100:.1f}% "
                f"message={job.get('message') or ''}",
                flush=True,
            )
            last_snapshot = snapshot
            last_print_at = now

        if status_text in TERMINAL:
            final_job = job
            break

        time.sleep(max(0.1, args.poll_interval))

    if final_job is None:
        print("timed out waiting for detect job", file=sys.stderr)
        return 1
    if final_job.get("status") != "succeeded":
        print(
            "detect job did not succeed: "
            + str(final_job.get("status"))
            + " "
            + str(final_job.get("error") or ""),
            file=sys.stderr,
        )
        return 1

    result = final_job.get("result")
    if not isinstance(result, dict) or not result.get("ok"):
        print("detect job returned an invalid result", file=sys.stderr)
        return 1

    events = final_job.get("events")
    if not isinstance(events, list):
        print("detect job has no event journal", file=sys.stderr)
        return 1

    phases = [
        str(event.get("phase") or "")
        for event in events
        if isinstance(event, dict)
    ]
    cursor = 0
    for required in REQUIRED_PHASES:
        try:
            cursor = phases.index(required, cursor) + 1
        except ValueError:
            print(
                f"missing ordered phase {required!r}; events={phases}",
                file=sys.stderr,
            )
            return 1

    progress_values = [
        float(event.get("progress") or 0.0)
        for event in events
        if isinstance(event, dict)
    ]
    if any(
        later + 1e-6 < earlier
        for earlier, later in zip(progress_values, progress_values[1:])
    ):
        print(
            f"job progress is not monotonic: {progress_values}",
            file=sys.stderr,
        )
        return 1

    status, body = request(
        args.host,
        args.port,
        "GET",
        "/api/detect/jobs?jobId=" + job_id,
        headers=headers,
    )
    if status != 200:
        print(
            f"persistence query failed: HTTP {status}",
            file=sys.stderr,
        )
        return 1
    persisted = decode_json(body, "persistence query").get("job") or {}
    if persisted.get("id") != job_id or persisted.get("status") != "succeeded":
        print("persisted job check failed", file=sys.stderr)
        return 1

    issues = result.get("issues") or []
    pcb = result.get("pcb") or {}
    print(
        f"result: issues={len(issues)} pcbs={pcb.get('pcbTotal')}",
        flush=True,
    )
    print(
        "phases=" + " -> ".join(observed_phases),
        flush=True,
    )
    print("SMOKE DETECT JOB OK", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
