#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Print the latest succeeded detect job ID."
    )
    parser.add_argument(
        "--jobs-root",
        default="runs/.jobs",
    )
    parser.add_argument("--kind", default="detect")
    args = parser.parse_args()

    database = Path(args.jobs_root) / "jobs.sqlite3"
    if not database.is_file():
        print(f"job database not found: {database}", file=sys.stderr)
        return 1

    connection = sqlite3.connect(database)
    try:
        row = connection.execute(
            "SELECT id FROM jobs "
            "WHERE kind = ? AND status = 'succeeded' "
            "ORDER BY created_at DESC LIMIT 1",
            (args.kind,),
        ).fetchone()
    finally:
        connection.close()

    if row is None:
        print("no succeeded detect job found", file=sys.stderr)
        return 1

    print(row[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
