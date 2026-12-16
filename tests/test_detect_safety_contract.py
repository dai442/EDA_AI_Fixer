#!/usr/bin/env python3
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
detect_source = (ROOT / "src" / "detect.cpp").read_text(encoding="utf-8")
safety_source = (ROOT / "src" / "safety_clearance.cpp").read_text(
    encoding="utf-8"
)
detect_all_source = (ROOT / "scripts" / "detect_all.py").read_text(
    encoding="utf-8"
)

for required in (
    "eda.pcb_PrimitiveFill.getAll()",
    "primitiveFill.getState_ComplexPolygon()",
    "primitiveFill.getState_FillMode()",
    "const isGridFill = fill.fill === false;",
    "highLowVoltagePathSources(fill.path)",
    "strokePaths: clearanceStrokes",
    "edgeFinding(surface.kind === 'Fill' ? 'Fill' : 'Poured'",
    "highLowVoltageDensify(",
    "rawPadSides > 2",
    "high_low_voltage_config_json",
):
    assert required in detect_source, required

assert "if (!fill || !fill.fill || !fill.path) continue;" not in detect_source
assert "padSides <= 2" not in detect_source
assert (
    '"for (const surface of edgeCopperSurfaces) { "\n'
    '        "        pouredEdgeCheckSkipped += 1; "\n'
    '        "        continue; "'
) not in detect_source

assert 'kind == "POUR" || kind == "FILL"' in safety_source
assert "object.stroke_paths" in safety_source
assert "object.stroke_width_mil" in safety_source

for field in (
    "pouredGridFillCount",
    "primitiveFillCount",
    "primitiveFillUnsupportedCount",
):
    assert field in detect_all_source, field

print("detect safety contract tests passed")
