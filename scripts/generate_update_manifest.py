#!/usr/bin/env python3
"""Generate latest.json for a GitHub Release."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import app_update


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate the Windows update manifest."
    )
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--dist", default="")
    parser.add_argument("--version", default="")
    parser.add_argument("--tag", default="")
    parser.add_argument("--minimum-version", default="0.2.0")
    parser.add_argument("--notes", default="")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    dist = Path(args.dist).resolve() if args.dist else root / "dist"
    version = args.version.strip() or app_update.read_current_version(root)
    manifest = app_update.build_release_manifest(
        dist,
        version,
        tag=args.tag.strip() or None,
        minimum_version=args.minimum_version,
        notes=args.notes,
    )
    output = dist / "latest.json"
    output.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"update_manifest={output}")
    print(f"update_version={manifest['version']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
