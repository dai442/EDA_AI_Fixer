#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
WIN_REPO="/mnt/d/work/EDA_AI_Fixer"
WIN_REPO_POWERSHELL='D:\work\EDA_AI_Fixer'

echo "=== sync Windows source mirror ==="
python3 "$REPO_ROOT/packaging/windows/sync_windows_mirror.py" \
  --source "$REPO_ROOT" \
  --target "$WIN_REPO"

echo "=== Linux/WSL configure and build ==="
cmake -S "$REPO_ROOT" -B "$REPO_ROOT/build" -DCMAKE_BUILD_TYPE=Release
cmake --build "$REPO_ROOT/build" -j"$(nproc)"

echo "=== Linux/WSL CTest ==="
ctest --test-dir "$REPO_ROOT/build" --output-on-failure

echo "=== Windows release ==="
powershell.exe -NoProfile -ExecutionPolicy Bypass \
  -File "$WIN_REPO_POWERSHELL\packaging\windows\release.ps1" "$@"
