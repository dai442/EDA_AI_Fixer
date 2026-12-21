#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from process_control import process_is_alive


TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


def pid_is_alive(pid: int) -> bool:
    return process_is_alive(pid)


class JobStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "jobs.sqlite3"
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.db_path),
            timeout=10.0,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    phase TEXT NOT NULL DEFAULT '',
                    progress REAL NOT NULL DEFAULT 0,
                    message TEXT NOT NULL DEFAULT '',
                    result_json TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    attempt INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 1,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    started_at REAL NOT NULL DEFAULT 0,
                    heartbeat_at REAL NOT NULL DEFAULT 0,
                    finished_at REAL NOT NULL DEFAULT 0,
                    pid INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS job_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    ts REAL NOT NULL,
                    phase TEXT NOT NULL DEFAULT '',
                    progress REAL NOT NULL DEFAULT 0,
                    message TEXT NOT NULL DEFAULT '',
                    data_json TEXT NOT NULL DEFAULT ''
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_jobs_status_created
                ON jobs(status, created_at, id)
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_events_job
                ON job_events(job_id, id)
                """
            )
        finally:
            connection.close()

    @staticmethod
    def _job_from_row(row: sqlite3.Row) -> dict[str, Any]:
        job = dict(row)
        payload_raw = job.pop("payload_json") or "{}"
        result_raw = job.pop("result_json") or ""
        job["payload"] = json.loads(payload_raw)
        job["result"] = json.loads(result_raw) if result_raw else None
        job["cancel_requested"] = bool(job["cancel_requested"])
        return job

    @staticmethod
    def _append_event(
        connection: sqlite3.Connection,
        job_id: str,
        ts: float,
        phase: str,
        progress: float,
        message: str,
        data: Any = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO job_events (
                job_id, ts, phase, progress, message, data_json
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                ts,
                str(phase or ""),
                float(progress),
                str(message or ""),
                json.dumps(data, ensure_ascii=False)
                if data is not None else "",
            ),
        )

    def enqueue(
        self,
        kind: str,
        payload: dict[str, Any] | None = None,
        max_attempts: int = 1,
    ) -> str:
        kind_text = str(kind or "").strip()
        if not kind_text:
            raise ValueError("job kind is required")
        if not isinstance(payload, dict):
            raise ValueError("job payload must be an object")
        now = time.time()
        job_id = f"{int(now * 1000)}-{uuid.uuid4().hex[:8]}"
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO jobs (
                    id, kind, payload_json, status, phase, progress,
                    message, max_attempts, created_at
                ) VALUES (?, ?, ?, 'queued', 'queued', 0, ?, ?, ?)
                """,
                (
                    job_id,
                    kind_text,
                    json.dumps(payload, ensure_ascii=False),
                    "queued",
                    max(1, int(max_attempts)),
                    now,
                ),
            )
            self._append_event(
                connection,
                job_id,
                now,
                "queued",
                0.0,
                "queued",
            )
            connection.execute("COMMIT")
            return job_id
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def claim_next(
        self,
        kind: str | None = None,
        worker_pid: int | None = None,
    ) -> dict[str, Any] | None:
        now = time.time()
        pid = os.getpid() if worker_pid is None else int(worker_pid)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            if kind:
                row = connection.execute(
                    """
                    SELECT id FROM jobs
                    WHERE status = 'queued' AND kind = ?
                    ORDER BY created_at, id
                    LIMIT 1
                    """,
                    (kind,),
                ).fetchone()
            else:
                row = connection.execute(
                    """
                    SELECT id FROM jobs
                    WHERE status = 'queued'
                    ORDER BY created_at, id
                    LIMIT 1
                    """
                ).fetchone()
            if row is None:
                connection.execute("COMMIT")
                return None
            job_id = str(row["id"])
            connection.execute(
                """
                UPDATE jobs
                SET status = 'running',
                    phase = 'starting',
                    progress = 0,
                    message = 'claimed',
                    attempt = attempt + 1,
                    pid = ?,
                    started_at = ?,
                    heartbeat_at = ?,
                    finished_at = 0
                WHERE id = ? AND status = 'queued'
                """,
                (pid, now, now, job_id),
            )
            self._append_event(
                connection,
                job_id,
                now,
                "starting",
                0.0,
                "claimed",
            )
            connection.execute("COMMIT")
            return self.get(job_id)
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def update_progress(
        self,
        job_id: str,
        phase: str,
        progress: float,
        message: str = "",
        data: Any = None,
    ) -> dict[str, Any]:
        now = time.time()
        value = max(0.0, min(1.0, float(progress)))
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status FROM jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"job not found: {job_id}")
            if str(row["status"]) in TERMINAL_STATUSES:
                connection.execute("COMMIT")
                return self.get(job_id)
            connection.execute(
                """
                UPDATE jobs
                SET phase = ?,
                    progress = ?,
                    message = ?,
                    heartbeat_at = ?
                WHERE id = ?
                """,
                (phase, value, message, now, job_id),
            )
            self._append_event(
                connection,
                job_id,
                now,
                phase,
                value,
                message,
                data,
            )
            connection.execute("COMMIT")
            return self.get(job_id)
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def heartbeat(self, job_id: str) -> dict[str, Any]:
        now = time.time()
        connection = self._connect()
        try:
            connection.execute(
                "UPDATE jobs SET heartbeat_at = ? WHERE id = ?",
                (now, job_id),
            )
            return self.get(job_id)
        finally:
            connection.close()

    def complete(
        self,
        job_id: str,
        result: Any = None,
    ) -> dict[str, Any]:
        now = time.time()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status FROM jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"job not found: {job_id}")
            connection.execute(
                """
                UPDATE jobs
                SET status = 'succeeded',
                    phase = 'completed',
                    progress = 1,
                    message = 'completed',
                    result_json = ?,
                    error = '',
                    heartbeat_at = ?,
                    finished_at = ?
                WHERE id = ?
                """,
                (
                    json.dumps(result, ensure_ascii=False)
                    if result is not None else "",
                    now,
                    now,
                    job_id,
                ),
            )
            self._append_event(
                connection,
                job_id,
                now,
                "completed",
                1.0,
                "completed",
                result,
            )
            connection.execute("COMMIT")
            return self.get(job_id)
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def fail(self, job_id: str, error: str) -> dict[str, Any]:
        now = time.time()
        message = str(error or "job failed")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status FROM jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"job not found: {job_id}")
            connection.execute(
                """
                UPDATE jobs
                SET status = 'failed',
                    phase = 'failed',
                    message = ?,
                    error = ?,
                    heartbeat_at = ?,
                    finished_at = ?
                WHERE id = ?
                """,
                (message, message, now, now, job_id),
            )
            self._append_event(
                connection,
                job_id,
                now,
                "failed",
                0.0,
                message,
            )
            connection.execute("COMMIT")
            return self.get(job_id)
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def mark_cancelled(
        self,
        job_id: str,
        message: str = "cancelled",
    ) -> dict[str, Any]:
        now = time.time()
        text = str(message or "cancelled")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status FROM jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"job not found: {job_id}")
            connection.execute(
                """
                UPDATE jobs
                SET status = 'cancelled',
                    phase = 'cancelled',
                    message = ?,
                    error = '',
                    cancel_requested = 1,
                    heartbeat_at = ?,
                    finished_at = ?
                WHERE id = ?
                """,
                (text, now, now, job_id),
            )
            self._append_event(
                connection,
                job_id,
                now,
                "cancelled",
                0.0,
                text,
            )
            connection.execute("COMMIT")
            return self.get(job_id)
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def request_cancel(self, job_id: str) -> dict[str, Any]:
        now = time.time()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status FROM jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"job not found: {job_id}")
            status = str(row["status"])
            if status == "queued":
                connection.execute(
                    """
                    UPDATE jobs
                    SET status = 'cancelled',
                        phase = 'cancelled',
                        message = 'cancelled before start',
                        finished_at = ?
                    WHERE id = ?
                    """,
                    (now, job_id),
                )
                self._append_event(
                    connection,
                    job_id,
                    now,
                    "cancelled",
                    0.0,
                    "cancelled before start",
                )
            elif status == "running":
                connection.execute(
                    """
                    UPDATE jobs
                    SET cancel_requested = 1,
                        message = 'cancel requested'
                    WHERE id = ?
                    """,
                    (job_id,),
                )
                self._append_event(
                    connection,
                    job_id,
                    now,
                    "cancel-requested",
                    0.0,
                    "cancel requested",
                )
            connection.execute("COMMIT")
            return self.get(job_id)
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def get(self, job_id: str) -> dict[str, Any] | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                return None
            job = self._job_from_row(row)
            events = connection.execute(
                """
                SELECT ts, phase, progress, message, data_json
                FROM job_events
                WHERE job_id = ?
                ORDER BY id
                """,
                (job_id,),
            ).fetchall()
            job["events"] = [
                {
                    "ts": event["ts"],
                    "phase": event["phase"],
                    "progress": event["progress"],
                    "message": event["message"],
                    "data": json.loads(event["data_json"])
                    if event["data_json"] else None,
                }
                for event in events
            ]
            return job
        finally:
            connection.close()

    def list_jobs(
        self,
        limit: int = 50,
        status: str = "",
    ) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            if status:
                rows = connection.execute(
                    """
                    SELECT * FROM jobs
                    WHERE status = ?
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                    """,
                    (status, max(1, int(limit))),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM jobs
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                    """,
                    (max(1, int(limit)),),
                ).fetchall()
            return [self._job_from_row(row) for row in rows]
        finally:
            connection.close()

    def recover_orphaned(
        self,
        requeue_kinds: set[str] | None = None,
        stale_seconds: float = 0.0,
    ) -> list[str]:
        requeue = set(requeue_kinds or set())
        now = time.time()
        recovered: list[str] = []
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT * FROM jobs WHERE status = 'running'"
            ).fetchall()
            for row in rows:
                job_id = str(row["id"])
                pid = int(row["pid"] or 0)
                heartbeat = float(row["heartbeat_at"] or 0.0)
                alive = pid_is_alive(pid)
                if alive and (
                    stale_seconds <= 0
                    or heartbeat <= 0
                    or now - heartbeat <= stale_seconds
                ):
                    continue
                can_requeue = (
                    str(row["kind"]) in requeue
                    and int(row["attempt"]) < int(row["max_attempts"])
                )
                if can_requeue:
                    connection.execute(
                        """
                        UPDATE jobs
                        SET status = 'queued',
                            phase = 'queued',
                            progress = 0,
                            message = 'requeued after orphaned worker',
                            pid = 0,
                            started_at = 0,
                            heartbeat_at = 0,
                            finished_at = 0,
                            error = ''
                        WHERE id = ?
                        """,
                        (job_id,),
                    )
                    self._append_event(
                        connection,
                        job_id,
                        now,
                        "queued",
                        0.0,
                        "requeued after orphaned worker",
                    )
                else:
                    connection.execute(
                        """
                        UPDATE jobs
                        SET status = 'failed',
                            phase = 'orphaned',
                            message = 'worker disappeared',
                            error = 'worker disappeared',
                            finished_at = ?
                        WHERE id = ?
                        """,
                        (now, job_id),
                    )
                    self._append_event(
                        connection,
                        job_id,
                        now,
                        "orphaned",
                        0.0,
                        "worker disappeared",
                    )
                recovered.append(job_id)
            connection.execute("COMMIT")
            return recovered
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
