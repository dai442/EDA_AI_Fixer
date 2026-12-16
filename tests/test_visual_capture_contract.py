#!/usr/bin/env python3
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
detect_source = (ROOT / "src" / "detect.cpp").read_text(encoding="utf-8")
capture_source = (ROOT / "src" / "visual_capture.cpp").read_text(
    encoding="utf-8"
)

assert 'evidence["boundsMil"]' in detect_source
assert '{"minX", min_x}' in detect_source
assert '{"maxY", max_y}' in detect_source

for marker in (
    "const drawSafetyEvidence =",
    "const safetyHigh = evidence.highVoltageObject;",
    "const safetyLow = evidence.lowVoltageObject;",
    "const safetyViaA = evidence.viaA;",
    "const safetyViaB = evidence.viaB;",
    "强电/弱电安全间距不足",
    "不同网络过孔间距不足",
    "实测 ${gap.toFixed(2)} mm",
    "context2d.fillRect(x, y, boxWidth, boxHeight);",
    "context2d.setLineDash([12, 8]);",
    "const mapPoint = point => ({",
    "eda.dmt_EditorControl.zoomToRegion(",
    "{viewport: annotationViewport}",
    "'safety-copper-pair'",
    "blob, targetLabel, snapshotOverlay",
):
    assert marker in capture_source, marker

print("visual capture contract tests passed")
