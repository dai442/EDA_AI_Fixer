#!/usr/bin/env python3
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STUDIO = (ROOT / "web" / "studio.html").read_text(encoding="utf-8")
SERVER = (ROOT / "web" / "server.py").read_text(encoding="utf-8")
INDEX = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
README = (ROOT / "README.md").read_text(encoding="utf-8")


for marker in (
    'request("/api/detect"',
    'method: "POST"',
    'credentials: "same-origin"',
    "X-EDA-CSRF-Token",
    "eda-csrf-token",
    "window.studioBridge",
    "getPathForFile",
    'initial.get("autostart") === "1"',
    "selectedBoardIndex",
    "function issueBoardIndex",
    'data-board-index="${boardIndex === null ? "all" : boardIndex}"',
    "全部 PCB",
    "禁止打样",
    "最危险对象对",
    "展开完整证据 JSON",
    "不调用云端模型",
    "issueBoardName(issue, boards)",
):
    assert marker in STUDIO, f"missing Studio marker: {marker}"

assert STUDIO.count('request("/api/detect"') == 1

for forbidden in (
    "/api/apply",
    "/api/plan",
    "/api/safe-run",
    "apply_plan",
    "safe_run",
    "saveProject(",
    "eval(",
    "new Function",
    "http://",
    "https://",
):
    assert forbidden not in STUDIO, (
        f"Studio must stay read-only and local; found: {forbidden}"
    )

assert (
    'parsed.path in {"/", "/studio", "/studio/"}' in SERVER
), "Studio route is missing"
assert '"studio.html"' in SERVER
assert 'href="/studio"' in INDEX
assert "Studio 可视化体检" in INDEX
assert "/studio?project=" in README
assert "autostart=1" in README
assert "window.studioBridge.getPathForFile" in README

print("Studio contract tests passed")
