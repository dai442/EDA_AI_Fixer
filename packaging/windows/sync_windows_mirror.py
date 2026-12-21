#!/usr/bin/env python3
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

TOP_LEVEL_FILES = (
    "CMakeLists.txt",
    "VERSION",
    "README.md",
    "LICENSE",
    "INDUSTRIAL_BOUNDARIES.md",
    "models.example.json",
    "rules.example.json",
    "device-semantics.example.json",
)

DIRECTORIES = (
    "src",
    "scripts",
    "contracts",
    "web",
    "tests",
    "packaging",
    "desktop",
    "docs",
    "validation",
)

EXCLUDED_PARTS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}
EXCLUDED_REPO_PATHS = {
    "web/server.log",
    "web/server.pid",
}


def is_excluded(relative: Path) -> bool:
    if any(part in EXCLUDED_PARTS for part in relative.parts):
        return True
    if relative.suffix.lower() in {".pyc", ".pyo"}:
        return True
    return relative.as_posix() in EXCLUDED_REPO_PATHS


def sync_directories(source_root: Path, target_root: Path) -> None:
    for directory in DIRECTORIES:
        source_dir = source_root / directory
        target_dir = target_root / directory
        if not source_dir.is_dir():
            continue

        target_dir.mkdir(parents=True, exist_ok=True)
        source_files: set[str] = set()

        for source_file in source_dir.rglob("*"):
            if not source_file.is_file():
                continue
            relative = source_file.relative_to(source_dir)
            repo_relative = Path(directory) / relative
            if is_excluded(repo_relative):
                continue

            destination = target_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, destination)
            source_files.add(relative.as_posix())

        for target_file in list(target_dir.rglob("*")):
            if not target_file.is_file():
                continue
            relative = target_file.relative_to(target_dir)
            if is_excluded(Path(directory) / relative):
                continue
            if relative.as_posix() not in source_files:
                target_file.unlink()

        directories = sorted(
            (path for path in target_dir.rglob("*") if path.is_dir()),
            key=lambda path: len(path.parts),
            reverse=True,
        )
        for directory_path in directories:
            if any(part in EXCLUDED_PARTS for part in directory_path.parts):
                continue
            try:
                directory_path.rmdir()
            except OSError:
                pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--target", required=True)
    args = parser.parse_args()

    source_root = Path(args.source).resolve()
    target_root = Path(args.target).resolve()

    if source_root == target_root:
        raise SystemExit("source and target must be different directories")
    if not (source_root / "CMakeLists.txt").is_file():
        raise SystemExit(f"source is not EDA_AI_Fixer: {source_root}")

    target_root.mkdir(parents=True, exist_ok=True)

    for name in TOP_LEVEL_FILES:
        source_file = source_root / name
        if source_file.is_file():
            shutil.copy2(source_file, target_root / name)

    sync_directories(source_root, target_root)
    print(f"synced {source_root} -> {target_root}")


if __name__ == "__main__":
    main()
