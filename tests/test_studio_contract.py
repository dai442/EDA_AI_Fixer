#!/usr/bin/env python3
import base64
import importlib.util
import json
from pathlib import Path
import sys
import tempfile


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
    "全部电路板",
    "禁止打样",
    "最危险对象对",
    "展开完整检测证据（原始数据）",
    "不调用云端模型",
    "issueBoardName(issue, boards)",
    'request("/api/studio-evidence"',
    "真实安全证据截图",
    "真实安全证据图",
    "imageDataUrl",
    "openLightbox",
    "buildIssueGroups",
    "renderIssueGroups",
    "处同类问题",
    "跨层投影检查",
    "同层间距检查",
    "禁止执行",
    "人工确认",
    "铜层填充图元",
):
    assert marker in STUDIO, f"missing Studio marker: {marker}"

assert STUDIO.count('request("/api/detect"') == 1
assert STUDIO.count('request("/api/studio-evidence"') == 1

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
    "SAFETY GATE",
    "PrimitiveFill",
):
    assert forbidden not in STUDIO, (
        f"Studio must stay read-only and local; found: {forbidden}"
    )

assert (
    'parsed.path in {"/", "/studio", "/studio/"}' in SERVER
), "Studio route is missing"
assert 'parsed.path == "/api/studio-evidence"' in SERVER
assert "def load_studio_evidence(" in SERVER
assert '"studio.html"' in SERVER
assert 'href="/studio"' in INDEX
assert "Studio 可视化体检" in INDEX
assert "/studio?project=" in README
assert "autostart=1" in README
assert "window.studioBridge.getPathForFile" in README


SPEC = importlib.util.spec_from_file_location(
    "studio_contract_server",
    ROOT / "web" / "server.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mNk+M/wHwAF/gL+Xc8WAAAAAElFTkSuQmCC"
)
with tempfile.TemporaryDirectory() as temp_dir:
    directory = Path(temp_dir)
    (directory / "safety-evidence-projected.png").write_bytes(PNG_BYTES)
    (directory / "safety-reference-report.json").write_text(
        json.dumps({
            "generatedAtUnix": 1797412305,
            "project": {
                "sourcePath": "/private/hidden.epro2",
                "kind": "epro2",
                "schematicName": "测试原理图",
            },
            "visualEvidence": {
                "items": {
                    "projected": {
                        "pcbName": "测试板",
                        "highVoltageNet": "强电网络",
                        "lowVoltageNet": "弱电网络",
                        "copperEdgeGapMm": 0.0,
                        "requiredClearanceMm": 2.54,
                        "copperOverlap": True,
                    },
                },
            },
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    result = MODULE.load_studio_evidence(directory)
    assert result["ok"] is True
    assert result["available"] is True
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["label"] == "跨层投影检查"
    assert item["imageDataUrl"].startswith("data:image/png;base64,")
    assert item["copperOverlap"] is True
    assert result["project"] == {
        "kind": "epro2",
        "schematicName": "测试原理图",
    }

print("Studio contract tests passed")
