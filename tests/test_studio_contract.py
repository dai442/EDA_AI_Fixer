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
    'request("/api/detect/jobs"',
    'request("/api/detect/jobs/cancel"',
    "waitForDetectJob",
    "updateProgressFromJob",
    "resumeSavedDetection",
    "progressFill",
    "cancelDetectButton",
    "sessionStorage",
    "encodeURIComponent(jobId)",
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
    "禁止自动放行",
    "非认证签核",
    "二维铜边筛查",
    "最危险对象对",
    "展开完整检测证据（原始数据）",
    "不调用云端模型",
    "issueBoardName(issue, boards)",
    'request("/api/studio-evidence"',
    'request("/api/studio-evidence/capture"',
    "当前工程安全证据",
    "生成安全证据图",
    "generateEvidenceButton",
    "selectPrimarySafetyIssue",
    "loadProjectEvidence",
    "generateEvidenceImage",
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
    'classList.add("demo-mode")',
    "demo-mode",
    "demo-command-deck",
    "demo-gauge-value",
    "demo-boundary-card",
    "demoLiveTitle",
    "demo-phase-rail",
    "demo-result-strip",
    "requestFullscreen",
    "replayJob",
    "loadReplayJob",
    "REAL RUN REPLAY",
    "历史真实运行回放",
    "academic-cover",
    "studio-cover.svg",
    "studio-icon.svg",
    "RESEARCH PROTOTYPE · DETERMINISTIC EDA SAFETY",
    "Deterministic Safety Verification for Electronic Design Automation",
    "SCOPE &amp; LIMITATIONS",
    "VERIFICATION<br>WORKFLOW",
):
    assert marker in STUDIO, f"missing Studio marker: {marker}"

assert 'request("/api/detect"' not in STUDIO
assert STUDIO.count('request("/api/detect/jobs"') == 1
assert STUDIO.count('request("/api/detect/jobs/cancel"') == 1
assert 'resumeSavedDetection();' in STUDIO
assert STUDIO.count('request("/api/studio-evidence"') == 1
assert STUDIO.count('request("/api/studio-evidence/capture"') == 1
assert "loadEvidenceGallery()" not in STUDIO
assert (
    STUDIO.index('id="results"')
    < STUDIO.index('id="evidenceSection"')
    < STUDIO.index('id="boardTabs"')
), "evidence controls must stay inside detection results"


for obsolete in (
    "COMPETITION DEMO",
    "MISSION CONTROL",
    "SAFETY ENVELOPE",
):
    assert obsolete not in STUDIO, (
        f"obsolete cyber-style label still present: {obsolete}"
    )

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
assert 'parsed.path == "/api/studio-evidence/capture"' in SERVER
assert "def load_studio_evidence(" in SERVER
assert "def capture_studio_evidence(" in SERVER
assert "def studio_project_key(" in SERVER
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
    root = Path(temp_dir)
    project_a = root / "board-a.epro2"
    project_b = root / "board-b.epro2"
    project_a.write_bytes(b"board-a")
    project_b.write_bytes(b"board-b")
    runs_root = root / "runs"

    key_a = MODULE.studio_project_key(project_a)
    evidence_dir = runs_root / "studio-evidence" / key_a
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "safety-evidence-projected.png").write_bytes(PNG_BYTES)
    (evidence_dir / "manifest.json").write_text(
        json.dumps({
            "schemaVersion": 1,
            "projectKey": key_a,
            "generatedAtUnix": 1797412305,
            "project": {
                "kind": "epro2",
                "schematicName": "测试原理图",
            },
            "items": [{
                "layerMode": "projected",
                "pcbName": "测试板",
                "highVoltageNet": "强电网络",
                "lowVoltageNet": "弱电网络",
                "copperEdgeGapMm": 0.0,
                "requiredClearanceMm": 2.54,
                "copperOverlap": True,
            }],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    result = MODULE.load_studio_evidence(str(project_a), str(runs_root))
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

    other = MODULE.load_studio_evidence(str(project_b), str(runs_root))
    assert other["available"] is False
    assert other["items"] == []

    context_bin = root / "fake-context"
    visual_bin = root / "fake-visual-capture"
    context_bin.write_bytes(b"fake")
    visual_bin.write_bytes(b"fake")
    original_context = MODULE.CONTEXT_BIN
    original_visual = MODULE.VISUAL_CAPTURE_BIN
    original_run_binary = MODULE.run_binary

    def fake_run_binary(command, timeout=300):
        if "--session" not in command:
            return {
                "ok": True,
                "data": {
                    "sessionId": "session-1",
                    "projectId": "project-1",
                    "schematicName": "Schematic1",
                    "pageName": "P1",
                },
            }
        output = Path(command[command.index("--output") + 1])
        output.write_bytes(PNG_BYTES)
        return {
            "ok": True,
            "data": {
                "annotationMode": "safety-copper-pair",
                "annotation": {"layerMode": "same-layer"},
            },
        }

    MODULE.CONTEXT_BIN = context_bin
    MODULE.VISUAL_CAPTURE_BIN = visual_bin
    MODULE.run_binary = fake_run_binary
    try:
        captured = MODULE.capture_studio_evidence({
            "project": str(project_b),
            "schematic": "Schematic1",
            "page": "P1",
            "pcbName": "控制板",
            "issue": {
                "code": "HIGH_LOW_VOLTAGE_CLEARANCE",
                "evidence": {
                    "layerMode": "same-layer",
                    "highVoltageObject": {"kind": "track"},
                    "lowVoltageObject": {"kind": "pour"},
                    "highVoltageNet": "HV",
                    "lowVoltageNet": "GND",
                    "copperEdgeGapMm": 1.0,
                    "requiredClearanceMm": 2.54,
                    "copperOverlap": False,
                },
            },
        }, str(runs_root))
        assert captured["available"] is True
        assert len(captured["items"]) == 1
        assert captured["items"][0]["label"] == "同层间距检查"
        assert captured["items"][0]["imageDataUrl"].startswith(
            "data:image/png;base64,"
        )
        assert captured["project"]["schematicName"] == "Schematic1"

        reloaded = MODULE.load_studio_evidence(
            str(project_b),
            str(runs_root),
        )
        assert reloaded["available"] is True
        assert MODULE.load_studio_evidence(
            str(project_a),
            str(runs_root),
        )["items"][0]["label"] == "跨层投影检查"
    finally:
        MODULE.CONTEXT_BIN = original_context
        MODULE.VISUAL_CAPTURE_BIN = original_visual
        MODULE.run_binary = original_run_binary

print("Studio contract tests passed")
