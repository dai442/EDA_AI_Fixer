#!/usr/bin/env python3
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "latest_detect_job.py"


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    database = root / "jobs.sqlite3"
    connection = sqlite3.connect(database)
    try:
        connection.execute(
            "CREATE TABLE jobs ("
            "id TEXT PRIMARY KEY, kind TEXT, status TEXT, created_at REAL)"
        )
        connection.executemany(
            "INSERT INTO jobs (id, kind, status, created_at) VALUES (?, ?, ?, ?)",
            [
                ("old-detect", "detect", "succeeded", 1.0),
                ("failed-newer", "detect", "failed", 4.0),
                ("latest-detect", "detect", "succeeded", 3.0),
                ("other-kind", "other", "succeeded", 5.0),
            ],
        )
        connection.commit()
    finally:
        connection.close()

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--jobs-root", str(root)],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert result.stdout.strip() == "latest-detect", result.stdout

    empty = Path(temp) / "empty"
    empty.mkdir()
    connection = sqlite3.connect(empty / "jobs.sqlite3")
    try:
        connection.execute(
            "CREATE TABLE jobs ("
            "id TEXT PRIMARY KEY, kind TEXT, status TEXT, created_at REAL)"
        )
        connection.commit()
    finally:
        connection.close()

    missing = subprocess.run(
        [sys.executable, str(SCRIPT), "--jobs-root", str(empty)],
        text=True,
        capture_output=True,
        check=False,
    )
    assert missing.returncode == 1

print("latest detect job contract tests passed")
