#!/usr/bin/env python3
"""Generate and evaluate a temporary high/low-voltage reference PCB.

The source project is never modified. The runner converts or copies it to a
temporary .eprj3 workspace, opens a hidden EDA session, injects known copper
geometries through the official API, runs projected and same-layer detection,
and then removes the temporary workspace.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import eprj3_mutation_runner as runner  # noqa: E402

SCHEMA_VERSION = 1
MM_PER_MIL = 0.0254
TRACK_WIDTH_MIL = 10.0
TRACK_LENGTH_MIL = 200.0
FAIL_GAP_MM = 1.0
MID_GAP_MM = 2.5
PASS_GAP_MM = 2.6
REQUIRED_CLEARANCE_MM = 2.54
GAP_TOLERANCE_MM = 0.01


def log(message: str) -> None:
    print(f"[safety-reference] {message}", file=sys.stderr, flush=True)


def reference_nets(token: str) -> dict[str, str]:
    return {
        "high": f"EDA_REF_220V_{token}",
        "low3v3": f"EDA_REF_3V3_{token}",
        "lowGnd": f"EDA_REF_GND_{token}",
        "pour": f"EDA_REF_POUR_{token}",
    }


def rules_for_mode(
    mode: str, nets: dict[str, str]
) -> dict[str, Any]:
    return {
        "highLowVoltage": {
            "enabled": True,
            "clearanceMm": REQUIRED_CLEARANCE_MM,
            "layerMode": mode,
            "highVoltageNetPatterns": [nets["high"]],
            "lowVoltageNetPatterns": [
                nets["low3v3"],
                nets["lowGnd"],
                nets["pour"],
            ],
            "excludedDesignatorPatterns": [],
            "excludedComponentPatterns": [],
        }
    }


def build_injection_js(nets: dict[str, str]) -> str:
    config = json.dumps(nets, ensure_ascii=False)
    width = TRACK_WIDTH_MIL
    length = TRACK_LENGTH_MIL
    return f"""
const config = {config};
const mm = value => value / {MM_PER_MIL};
const width = {width};
const halfWidth = width / 2;
const length = {length};
const gapFail = mm({FAIL_GAP_MM});
const gapMid = mm({MID_GAP_MM});
const gapPass = mm({PASS_GAP_MM});
const clusterSpacing = 1000;

const asList = result => Array.isArray(result)
  ? result
  : (result && Array.isArray(result.value) ? result.value : []);

const pcbResult = await eda.dmt_Pcb.getAllPcbsInfo();
const allPcbs = asList(pcbResult);
const boardPcbs = allPcbs.filter(
  item => item && item.parentBoardName
);
const pcbs = boardPcbs.length ? boardPcbs : allPcbs;
if (!pcbs.length) {{
  throw new Error(
    "No PCB document found; getAllPcbsInfo=" +
    JSON.stringify(pcbResult)
  );
}}
const pcb = pcbs[0];
const tabId = await eda.dmt_EditorControl.openDocument(pcb.uuid);
if (!tabId || !(await eda.dmt_EditorControl.waitForDocumentReady(tabId))) {{
  throw new Error("PCB document did not become ready");
}}

const existingLines = asList(await eda.pcb_PrimitiveLine.getAll());
const existingVias = asList(await eda.pcb_PrimitiveVia.getAll());
const existingPads = asList(await eda.pcb_PrimitivePad.getAll());
let maxX = 0;
let maxY = 0;
const updateMax = (x, y) => {{
  if (Number.isFinite(x)) maxX = Math.max(maxX, x);
  if (Number.isFinite(y)) maxY = Math.max(maxY, y);
}};
for (const line of existingLines) {{
  updateMax(line.getState_StartX(), line.getState_StartY());
  updateMax(line.getState_EndX(), line.getState_EndY());
}}
for (const via of existingVias) {{
  updateMax(via.getState_X(), via.getState_Y());
}}
for (const pad of existingPads) {{
  updateMax(pad.getState_X(), pad.getState_Y());
}}

const baseX = Math.ceil((maxX + 10000) / 1000) * 1000;
const baseY = Math.ceil((maxY + 10000) / 1000) * 1000;
const created = {{}};

const remember = (key, object, expectedType) => {{
  if (!object) throw new Error("Failed to create " + key);
  const type = typeof object.getState_PrimitiveType === "function"
    ? object.getState_PrimitiveType()
    : "";
  if (expectedType && type && String(type).toUpperCase() !== expectedType) {{
    throw new Error(
      "Unexpected primitive type for " + key + ": " + String(type)
    );
  }}
  created[key] = String(object.getState_PrimitiveId());
  return object;
}};

const addLine = async (key, net, layer, x1, y1, x2, y2) => {{
  let item;
  try {{
    item = await eda.pcb_PrimitiveLine.create(
      net, layer, x1, y1, x2, y2, width, false
    );
  }} catch (error) {{
    throw new Error(
      "create line " + key + ": " +
      (error && error.message ? error.message : String(error))
    );
  }}
  return remember(key, item, "LINE");
}};

const addPad = async (
  key, layer, padNumber, x, y, shape, net, hole, metallization
) => {{
  let item;
  try {{
    item = await eda.pcb_PrimitivePad.create(
      layer, padNumber, x, y, 0, shape, net, hole,
      0, 0, 0, metallization, 0
    );
  }} catch (error) {{
    throw new Error(
      "create pad " + key + ": " +
      (error && error.message ? error.message : String(error))
    );
  }}
  return remember(key, item, "PAD");
}};

const addVia = async (key, net, x, y, holeDiameter, diameter) => {{
  let item;
  try {{
    item = await eda.pcb_PrimitiveVia.create(
      net, x, y, holeDiameter, diameter, 0, null, null, false
    );
  }} catch (error) {{
    throw new Error(
      "create via " + key + ": " +
      (error && error.message ? error.message : String(error))
    );
  }}
  return remember(key, item, "VIA");
}};

const addArc = async (
  key, net, layer, startX, startY, endX, endY,
  arcAngle, lineWidth
) => {{
  let item;
  try {{
    item = await eda.pcb_PrimitiveArc.create(
      net, layer, startX, startY, endX, endY,
      arcAngle, lineWidth, 1, false
    );
  }} catch (error) {{
    throw new Error(
      "create arc " + key + ": " +
      (error && error.message ? error.message : String(error))
    );
  }}
  return remember(key, item, "ARC");
}};

const createPour = async (
  net, layer, centerX, centerY, size, name
) => {{
  let item;
  try {{
    const polygon = eda.pcb_MathPolygon.createPolygon([
      "R",
      centerX - size / 2,
      centerY + size / 2,
      size,
      size,
      0,
      0
    ]);
    if (!polygon) {{
      throw new Error("createPolygon returned undefined");
    }}
    item = await eda.pcb_PrimitivePour.create(
      net, layer, polygon, "solid", true, name, 0, 10, false
    );
  }} catch (error) {{
    throw new Error(
      "create pour " + name + ": " +
      (error && error.message ? error.message : String(error))
    );
  }}
  if (!item) throw new Error("create pour returned undefined: " + name);
  return item;
}};

// A: same-layer tracks, 1.0mm copper edge gap -> violation.
const xa = baseX;
const ya = baseY;
await addLine(
  "a_high_1mm", config.high, 1,
  xa, ya, xa + length, ya
);
await addLine(
  "a_low_3v3_1mm", config.low3v3, 1,
  xa, ya + width + gapFail, xa + length, ya + width + gapFail
);

// B: same-layer tracks, 2.6mm copper edge gap -> must pass 2.54mm.
const xb = baseX + clusterSpacing;
const yb = baseY;
await addLine(
  "b_high_2_6mm", config.high, 1,
  xb, yb, xb + length, yb
);
await addLine(
  "b_low_gnd_2_6mm", config.lowGnd, 1,
  xb, yb + width + gapPass, xb + length, yb + width + gapPass
);

// C: top-to-bottom crossing -> projected overlap, skipped by same-layer.
const xc = baseX + clusterSpacing * 2;
const yc = baseY;
await addLine(
  "c_high_top", config.high, 1,
  xc, yc, xc + length, yc
);
await addLine(
  "c_low_gnd_bottom", config.lowGnd, 2,
  xc + 100, yc - 100, xc + 100, yc + 100
);

// D: through-hole pad (MULTI=12), 1.0mm gap -> violation in both modes.
const xd = baseX + clusterSpacing * 3;
const yd = baseY;
await addLine(
  "d_high_track", config.high, 1,
  xd, yd, xd + length, yd
);
await addPad(
  "d_low_gnd_multi_pad", 12, "1",
  xd + 100, yd + halfWidth + 20 + gapFail,
  ["ELLIPSE", 40, 40], config.lowGnd, ["ROUND", 20], true
);

// E: all-layer via, 1.0mm gap -> violation in both modes.
const xe = baseX + clusterSpacing * 4;
const ye = baseY;
await addLine(
  "e_high_track", config.high, 1,
  xe, ye, xe + length, ye
);
await addVia(
  "e_low_3v3_via", config.low3v3,
  xe + 100, ye + halfWidth + 10 + gapFail,
  10, 20
);

// F: same-layer tracks, 2.5mm copper edge gap -> violation.
const xf = baseX + clusterSpacing * 5;
const yf = baseY;
await addLine(
  "f_high_2_5mm", config.high, 1,
  xf, yf, xf + length, yf
);
await addLine(
  "f_low_gnd_2_5mm", config.lowGnd, 1,
  xf, yf + width + gapMid, xf + length, yf + width + gapMid
);

// G: rounded rectangle pad, 1.0mm gap -> violation.
const xg = baseX + clusterSpacing * 6;
const yg = baseY;
await addLine(
  "g_high_track", config.high, 1,
  xg, yg, xg + length, yg
);
await addPad(
  "g_low_3v3_rounded_rect", 1, "2",
  xg + 100, yg + halfWidth + 10 + gapFail,
  ["RECT", 40, 20, 50], config.low3v3, null, false
);

// I: 90-degree arc, 1.0mm gap from its bottom endpoint to a low track.
const xi = baseX + clusterSpacing * 7;
const yi = baseY;
await addArc(
  "i_high_quarter_arc", config.high, 1,
  xi, yi + 200, xi + 200, yi, 90, width
);
await addLine(
  "i_low_gnd_arc_gap", config.lowGnd, 1,
  xi + 100, yi - width - gapFail,
  xi + 300, yi - width - gapFail
);

// J: real rebuilt copper pour inside the board, near existing footprint data.
const median = values => {{
  if (!values.length) return null;
  const sorted = values.slice().sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)];
}};
const existingPadXs = [];
const existingPadYs = [];
for (const pad of existingPads) {{
  const px = Number(pad.getState_X());
  const py = Number(pad.getState_Y());
  if (Number.isFinite(px) && Number.isFinite(py)) {{
    existingPadXs.push(px);
    existingPadYs.push(py);
  }}
}}
const padMedianX = median(existingPadXs);
const padMedianY = median(existingPadYs);
const pourSize = 300;
const pourCenterX = padMedianX !== null ? padMedianX : baseX;
const pourCenterY = padMedianY !== null ? padMedianY : baseY + 3000;
const jLength = Math.max(20, Math.min(length, pourSize - 20));
await addLine(
  "j_anchor_pour_net", config.pour, 1,
  baseX, baseY + 2000, baseX + 10, baseY + 2000
);
await addLine(
  "j_high_track", config.high, 1,
  pourCenterX - jLength / 2,
  pourCenterY + pourSize / 2 + halfWidth + gapFail,
  pourCenterX + jLength / 2,
  pourCenterY + pourSize / 2 + halfWidth + gapFail
);
let pourBorder = null;
let pourFillBBox = null;
let pourFillCount = 0;
try {{
  const candidate = await createPour(
    config.pour, 1, pourCenterX, pourCenterY, pourSize,
    "EDA_REF_POUR_" + config.pour
  );
  const borderId = String(candidate.getState_PrimitiveId());
  const rebuilt = asList(
    await eda.pcb_PrimitivePour.rebuildCopperRegionsByLayer(1)
  );
  const allPoured = asList(
    await eda.pcb_PrimitivePoured.getAll()
  );
  const ourPoured = allPoured.find(item =>
    String(item.getState_PourPrimitiveId()) === borderId
  ) || rebuilt.find(item =>
    String(item.getState_PourPrimitiveId()) === borderId
  );
  if (!ourPoured) {{
    throw new Error(
      "rebuilt pour not found for border " + borderId
    );
  }}
  const ourFills = (ourPoured.getState_PourFills() || []).filter(
    fill => fill && fill.fill && fill.path
  );
  if (!ourFills.length) {{
    throw new Error(
      "rebuilt pour " + borderId + " produced no fills"
    );
  }}
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const fill of ourFills) {{
    try {{
      const box = eda.sys_Math.getBBox(fill.path);
      const boxMinX = Number(box.minX) * 10;
      const boxMinY = Number(box.minY) * 10;
      const boxMaxX = Number(box.maxX) * 10;
      const boxMaxY = Number(box.maxY) * 10;
      if ([boxMinX, boxMinY, boxMaxX, boxMaxY].every(Number.isFinite)) {{
        minX = Math.min(minX, boxMinX);
        minY = Math.min(minY, boxMinY);
        maxX = Math.max(maxX, boxMaxX);
        maxY = Math.max(maxY, boxMaxY);
      }}
    }} catch (error) {{}}
  }}
  if (Number.isFinite(minX)) {{
    pourFillBBox = {{ minX, minY, maxX, maxY }};
    const targetMinX = pourCenterX - pourSize / 2;
    const targetMaxX = pourCenterX + pourSize / 2;
    const targetMinY = pourCenterY - pourSize / 2;
    const targetMaxY = pourCenterY + pourSize / 2;
    const overlapsTarget =
      maxX >= targetMinX && minX <= targetMaxX &&
      maxY >= targetMinY && minY <= targetMaxY;
    if (!overlapsTarget) {{
      throw new Error(
        "rebuilt pour fill is outside intended area: " +
        JSON.stringify({{
          fillBBox: pourFillBBox,
          target: {{
            minX: targetMinX, minY: targetMinY,
            maxX: targetMaxX, maxY: targetMaxY
          }}
        }})
      );
    }}
  }}
  pourFillCount = ourFills.length;
  pourBorder = candidate;
}} catch (error) {{
  throw new Error(
    "rebuild copper regions: " +
    (error && error.message ? error.message : String(error))
  );
}}
remember("j_low_pour", pourBorder, "POUR");

let persistedToDisk = false;
let persistWarning = "";
try {{
  if (
    eda.pcb_Document
    && typeof eda.pcb_Document.save === "function"
  ) {{
    const saved = await eda.pcb_Document.save();
    persistedToDisk = saved !== false;
    if (!persistedToDisk) {{
      persistWarning = "pcb_Document.save returned false";
    }}
  }}
}} catch (error) {{
  persistWarning = error && error.message
    ? String(error.message)
    : String(error);
}}
if (
  !persistedToDisk
  && eda.dmt_Project
  && typeof eda.dmt_Project.save === "function"
) {{
  try {{
    const saved = await eda.dmt_Project.save();
    persistedToDisk = saved !== false;
    if (!persistedToDisk && !persistWarning) {{
      persistWarning = "dmt_Project.save returned false";
    }}
  }} catch (error) {{
    persistWarning = error && error.message
      ? String(error.message)
      : String(error);
  }}
}}
if (!persistedToDisk && !persistWarning) {{
  persistWarning = "no PCB or project save API available";
}}

return {{
  pcbIndex: 0,
  pcbUuid: pcb.uuid,
  baseXMl: baseX,
  baseYMl: baseY,
  trackWidthMil: width,
  trackLengthMil: length,
  gapsMm: [{FAIL_GAP_MM}, {MID_GAP_MM}, {PASS_GAP_MM}],
  pourPlacementMode: "pcb-y-up-times10",
  pourCenterXMl: pourCenterX,
  pourCenterYMl: pourCenterY,
  pourSizeMil: pourSize,
  pourFillBBox,
  pourFillCount,
  nets: config,
  created,
  persistedToDisk,
  persistWarning
}};
"""


def expected_contract(
    mode: str, nets: dict[str, str]
) -> dict[str, Any]:
    if mode == "projected":
        pcb = {
            "layerMode": "projected",
            "layerAware": False,
            "layerSkippedPairs": 0,
            "analyzedPairs": 8,
            "violatingPairs": 8,
            "overlappingPairs": 1,
            "groupCount": 3,
            "diagnostics": 3,
            "candidateCount": 19,
            "highObjects": 9,
            "lowObjects": 10,
            "excludedObjects": 0,
            "unsupportedObjects": 0,
        }
        gnd_group = {
            "violationCount": 4,
            "overlappingPairCount": 1,
            "reportedPairCount": 4,
            "omittedPairCount": 0,
            "worstGapMm": 0.0,
            "requiredHighKinds": ["Arc"],
        }
    elif mode == "same-layer":
        pcb = {
            "layerMode": "same-layer",
            "layerAware": True,
            "layerSkippedPairs": 1,
            "analyzedPairs": 7,
            "violatingPairs": 7,
            "overlappingPairs": 0,
            "groupCount": 3,
            "diagnostics": 3,
            "candidateCount": 19,
            "highObjects": 9,
            "lowObjects": 10,
            "excludedObjects": 0,
            "unsupportedObjects": 0,
        }
        gnd_group = {
            "violationCount": 3,
            "overlappingPairCount": 0,
            "reportedPairCount": 3,
            "omittedPairCount": 0,
            "worstGapMm": FAIL_GAP_MM,
            "requiredHighKinds": ["Arc"],
        }
    else:
        raise ValueError(f"unsupported layer mode: {mode}")

    return {
        "pcb": pcb,
        "groups": {
            f"{nets['high']}|{nets['low3v3']}": {
                "violationCount": 3,
                "overlappingPairCount": 0,
                "reportedPairCount": 3,
                "omittedPairCount": 0,
                "worstGapMm": FAIL_GAP_MM,
                "requiredPadShapes": ["RECT"],
            },
            f"{nets['high']}|{nets['lowGnd']}": gnd_group,
            f"{nets['high']}|{nets['pour']}": {
                "violationCount": 1,
                "overlappingPairCount": 0,
                "reportedPairCount": 1,
                "omittedPairCount": 0,
                "worstGapLessThanMm": REQUIRED_CLEARANCE_MM,
                "requiredLowKinds": ["Pour"],
            },
        },
    }


def _close(
    left: Any,
    right: Any,
    tolerance: float = GAP_TOLERANCE_MM,
) -> bool:
    try:
        return abs(float(left) - float(right)) <= tolerance
    except (TypeError, ValueError):
        return False


def validate_reference_report(
    mode: str,
    nets: dict[str, str],
    report: dict[str, Any],
) -> dict[str, Any]:
    contract = expected_contract(mode, nets)
    pcb = report.get("pcb", {})
    checks: list[dict[str, Any]] = []

    def add_check(
        name: str,
        expected: Any,
        actual: Any,
        passed: bool | None = None,
    ) -> None:
        checks.append({
            "name": name,
            "expected": expected,
            "actual": actual,
            "passed": bool(
                passed if passed is not None else expected == actual
            ),
        })

    expected_pcb = contract["pcb"]
    mapping = {
        "layerMode": "highLowVoltageLayerMode",
        "layerAware": "highLowVoltageLayerAware",
        "layerSkippedPairs": "highLowVoltageLayerSkippedPairs",
        "analyzedPairs": "highLowVoltageAnalyzedPairs",
        "violatingPairs": "highLowVoltageViolatingPairs",
        "overlappingPairs": "highLowVoltageOverlappingPairs",
        "groupCount": "highLowVoltageGroupCount",
        "diagnostics": "highLowVoltageDiagnostics",
        "candidateCount": "highLowVoltageCandidateCount",
        "highObjects": "highLowVoltageHighObjects",
        "lowObjects": "highLowVoltageLowObjects",
        "excludedObjects": "highLowVoltageExcludedObjects",
        "unsupportedObjects": "highLowVoltageUnsupportedObjects",
    }
    for key, field in mapping.items():
        add_check(
            f"pcb.{field}",
            expected_pcb[key],
            pcb.get(field),
        )
    add_check(
        "pcb.highLowVoltagePourCheck",
        "included",
        pcb.get("highLowVoltagePourCheck"),
    )

    safety_issues = [
        item
        for item in report.get("issues", [])
        if isinstance(item, dict)
        and item.get("code") == "HIGH_LOW_VOLTAGE_CLEARANCE"
    ]
    add_check(
        "issueCount",
        expected_pcb["diagnostics"],
        len(safety_issues),
    )

    observed_groups: dict[str, dict[str, Any]] = {}
    for issue in safety_issues:
        evidence = issue.get("evidence") or {}
        key = (
            f"{evidence.get('highVoltageNet', '')}|"
            f"{evidence.get('lowVoltageNet', '')}"
        )
        observed_groups[key] = {
            "issue": issue,
            "violationCount": evidence.get("violationCount"),
            "overlappingPairCount": evidence.get(
                "overlappingPairCount"
            ),
            "reportedPairCount": evidence.get("reportedPairCount"),
            "omittedPairCount": evidence.get("omittedPairCount"),
            "worstGapMm": evidence.get("copperEdgeGapMm"),
        }

    for key, expected_group in contract["groups"].items():
        observed = observed_groups.get(key)
        if observed is None:
            for field in (
                "violationCount",
                "overlappingPairCount",
                "reportedPairCount",
                "omittedPairCount",
            ):
                if field in expected_group:
                    add_check(
                        f"{key}.{field}",
                        expected_group[field],
                        None,
                        False,
                    )
            if "worstGapMm" in expected_group:
                add_check(
                    f"{key}.worstGapMm",
                    expected_group["worstGapMm"],
                    None,
                    False,
                )
            if "worstGapLessThanMm" in expected_group:
                add_check(
                    f"{key}.worstGapLessThanMm",
                    expected_group["worstGapLessThanMm"],
                    None,
                    False,
                )
            continue
        for field in (
            "violationCount",
            "overlappingPairCount",
            "reportedPairCount",
            "omittedPairCount",
        ):
            add_check(
                f"{key}.{field}",
                expected_group[field],
                observed[field],
            )
        if "worstGapMm" in expected_group:
            add_check(
                f"{key}.worstGapMm",
                expected_group["worstGapMm"],
                observed["worstGapMm"],
                _close(
                    expected_group["worstGapMm"],
                    observed["worstGapMm"],
                ),
            )
        if "worstGapLessThanMm" in expected_group:
            limit = expected_group["worstGapLessThanMm"]
            actual_gap = observed["worstGapMm"]
            try:
                gap_ok = (
                    0.0 <= float(actual_gap) < float(limit)
                )
            except (TypeError, ValueError):
                gap_ok = False
            add_check(
                f"{key}.worstGapLessThanMm",
                limit,
                actual_gap,
                gap_ok,
            )
        required_pad_shapes = expected_group.get(
            "requiredPadShapes", []
        )
        if required_pad_shapes:
            issue = (observed_groups.get(key) or {}).get(
                "issue"
            ) or {}
            evidence = issue.get("evidence") or {}
            pairs = evidence.get("worstObjectPairs") or []
            observed_pad_shapes = {
                str(
                    (pair.get("lowVoltageObject") or {}).get(
                        "padShape", ""
                    )
                )
                for pair in pairs
                if isinstance(pair, dict)
                and (pair.get("lowVoltageObject") or {}).get(
                    "kind"
                )
                == "Pad"
            }
            for shape in required_pad_shapes:
                add_check(
                    f"{key}.padShape.{shape}",
                    True,
                    shape in observed_pad_shapes,
                )
            for pair in pairs:
                if not isinstance(pair, dict):
                    continue
                low = pair.get("lowVoltageObject") or {}
                if low.get("padShape") == "RECT":
                    add_check(
                        f"{key}.RECT.padCornerRound",
                        50.0,
                        low.get("padCornerRound"),
                        _close(
                            50.0, low.get("padCornerRound")
                        ),
                    )
                if low.get("padShape") == "NGON":
                    add_check(
                        f"{key}.NGON.padSides",
                        6,
                        low.get("padSides"),
                    )
        required_high_kinds = expected_group.get(
            "requiredHighKinds", []
        )
        if required_high_kinds:
            issue = (observed_groups.get(key) or {}).get(
                "issue"
            ) or {}
            evidence = issue.get("evidence") or {}
            pairs = evidence.get("worstObjectPairs") or []
            observed_high_kinds = {
                str(
                    (pair.get("highVoltageObject") or {}).get(
                        "kind", ""
                    )
                )
                for pair in pairs
                if isinstance(pair, dict)
            }
            for kind in required_high_kinds:
                add_check(
                    f"{key}.highKind.{kind}",
                    True,
                    kind in observed_high_kinds,
                )
            for pair in pairs:
                if not isinstance(pair, dict):
                    continue
                high = pair.get("highVoltageObject") or {}
                if high.get("kind") == "Arc":
                    add_check(
                        f"{key}.Arc.arcAngleDeg",
                        90.0,
                        high.get("arcAngleDeg"),
                        _close(
                            90.0, high.get("arcAngleDeg")
                        ),
                    )
        required_low_kinds = expected_group.get(
            "requiredLowKinds", []
        )
        if required_low_kinds:
            issue = (observed_groups.get(key) or {}).get(
                "issue"
            ) or {}
            evidence = issue.get("evidence") or {}
            pairs = evidence.get("worstObjectPairs") or []
            observed_low_kinds = {
                str(
                    (pair.get("lowVoltageObject") or {}).get(
                        "kind", ""
                    )
                )
                for pair in pairs
                if isinstance(pair, dict)
            }
            for kind in required_low_kinds:
                add_check(
                    f"{key}.lowKind.{kind}",
                    True,
                    kind in observed_low_kinds,
                )

    for key in contract["groups"]:
        issue = (observed_groups.get(key) or {}).get("issue") or {}
        evidence = issue.get("evidence") or {}
        policy = issue.get("policy") or {}
        add_check(
            f"{key}.policy",
            "refuse",
            policy.get("level"),
        )
        add_check(
            f"{key}.layerMode",
            mode,
            evidence.get("layerMode"),
        )
        add_check(
            f"{key}.layerAware",
            mode == "same-layer",
            evidence.get("layerAware"),
        )
        add_check(
            f"{key}.prototypeAllowed",
            False,
            evidence.get("prototypeAllowed"),
        )

    failures = [
        item for item in checks if not item["passed"]
    ]
    return {
        "mode": mode,
        "passed": not failures,
        "checks": checks,
        "failures": failures,
        "observedGroups": {
            key: {
                field: value
                for field, value in item.items()
                if field != "issue"
            }
            for key, item in observed_groups.items()
        },
    }


def run_detection(
    layout: runner.ProjectLayout,
    cli_path: str,
    session_id: str,
    rules_path: Path,
    output_path: Path,
    timeout: int,
) -> dict[str, Any]:
    env = os.environ.copy()
    env["EDA_CLI"] = cli_path
    env["EDA_FIXER_SESSION_ID"] = session_id
    env["EDA_RULES_FILE"] = str(rules_path)
    command = [
        sys.executable,
        str(runner.DETECT_ALL),
        "--project",
        str(layout.index_path),
        "--schematic",
        layout.schematic_name,
        "--page",
        layout.page_name,
        "--skip-drc",
    ]
    try:
        detect_all_source = runner.DETECT_ALL.read_text(
            encoding="utf-8", errors="ignore"
        )
    except OSError:
        detect_all_source = ""
    if "--stream-progress" in detect_all_source:
        command.append("--stream-progress")
    log(f"运行 {rules_path.stem.replace('rules-', '')} 检测...")
    with output_path.open(
        "w", encoding="utf-8", errors="replace"
    ) as stdout_file:
        completed = subprocess.run(
            command,
            cwd=str(ROOT),
            env=env,
            stdout=stdout_file,
            stderr=None,
            check=False,
            timeout=timeout,
        )
    stdout_text = output_path.read_text(
        encoding="utf-8", errors="replace"
    )
    payload = runner.parse_json_output(stdout_text)
    if completed.returncode != 0 or payload is None:
        raise RuntimeError(
            "detect_all.py failed\n"
            f"stdout:\n{stdout_text[-4000:]}\n"
            f"output file:\n{output_path}"
        )
    log(f"{rules_path.stem.replace('rules-', '')} 检测完成")
    return payload


def select_visual_issue(detection: dict[str, Any]) -> dict[str, Any] | None:
    candidates = []
    for issue in detection.get("issues", []):
        if not isinstance(issue, dict):
            continue
        if issue.get("code") != "HIGH_LOW_VOLTAGE_CLEARANCE":
            continue
        evidence = issue.get("evidence")
        if not isinstance(evidence, dict):
            continue
        if not isinstance(evidence.get("highVoltageObject"), dict) or not isinstance(
            evidence.get("lowVoltageObject"), dict
        ):
            continue
        try:
            gap = float(evidence.get("copperEdgeGapMm"))
        except (TypeError, ValueError):
            gap = float("inf")
        candidates.append((
            gap,
            0 if evidence.get("copperOverlap") else 1,
            str(issue.get("issueId") or ""),
            issue,
        ))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    return candidates[0][3]


def resolve_capture_context(
    execution_layout: Any,
    cli_path: str,
    session_id: str,
    timeout: int,
) -> dict[str, Any]:
    context_bin = ROOT / "build" / "context"
    if not context_bin.is_file():
        raise RuntimeError(f"context binary is missing: {context_bin}")
    command = [
        str(context_bin),
        "--project",
        str(execution_layout.index_path),
        "--schematic",
        execution_layout.schematic_name,
        "--page",
        execution_layout.page_name,
    ]
    env = os.environ.copy()
    env["EDA_CLI"] = cli_path
    env["EDA_FIXER_SESSION_ID"] = session_id
    completed = subprocess.run(
        command,
        cwd=str(ROOT),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        timeout=max(30, min(timeout, 180)),
    )
    payload = runner.parse_json_output(completed.stdout)
    if completed.returncode != 0 or not isinstance(payload, dict):
        raise RuntimeError(
            "failed to resolve visual capture context\n"
            f"stdout:\n{completed.stdout[-2000:]}\n"
            f"stderr:\n{completed.stderr[-2000:]}"
        )
    return payload


def capture_safety_visual(
    detection: dict[str, Any],
    context_data: dict[str, Any],
    issue_path: Path,
    output_path: Path,
    cli_path: str,
    timeout: int,
) -> dict[str, Any]:
    visual_bin = ROOT / "build" / "visual_capture"
    if not visual_bin.is_file():
        raise RuntimeError(f"visual_capture binary is missing: {visual_bin}")
    issue = select_visual_issue(detection)
    if issue is None:
        return {
            "captured": False,
            "reason": "no high-low-voltage clearance issue with visual evidence",
        }
    issue_path.parent.mkdir(parents=True, exist_ok=True)
    issue_path.write_text(
        json.dumps(issue, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()
    command = [
        str(visual_bin),
        "--session",
        str(context_data.get("sessionId") or ""),
        "--project-id",
        str(context_data.get("projectId") or ""),
        "--schematic",
        str(context_data.get("schematicName") or ""),
        "--page",
        str(context_data.get("pageName") or ""),
        "--issue-file",
        str(issue_path),
        "--output",
        str(output_path),
        "--cli",
        cli_path,
    ]
    detection_pcb = detection.get("pcb")
    if not isinstance(detection_pcb, dict):
        detection_pcb = {}
    pcb_name = str(
        issue.get("pcbName")
        or detection_pcb.get("pcbName", "")
        or ""
    ).strip()
    if pcb_name:
        command.extend(["--pcb-name", pcb_name])
    completed = subprocess.run(
        command,
        cwd=str(ROOT),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        timeout=max(30, min(timeout, 180)),
    )
    payload = runner.parse_json_output(completed.stdout)
    if (
        completed.returncode != 0
        or not isinstance(payload, dict)
        or not output_path.is_file()
    ):
        raise RuntimeError(
            "visual evidence capture failed\n"
            f"stdout:\n{completed.stdout[-2000:]}\n"
            f"stderr:\n{completed.stderr[-2000:]}"
        )
    evidence = issue.get("evidence") or {}
    return {
        "captured": True,
        "imagePath": str(output_path),
        "imageFile": output_path.name,
        "byteCount": output_path.stat().st_size,
        "issueId": issue.get("issueId", ""),
        "fingerprint": issue.get("fingerprint", ""),
        "pcbName": pcb_name,
        "highVoltageNet": evidence.get("highVoltageNet", ""),
        "lowVoltageNet": evidence.get("lowVoltageNet", ""),
        "copperEdgeGapMm": evidence.get("copperEdgeGapMm"),
        "requiredClearanceMm": evidence.get("requiredClearanceMm"),
        "copperOverlap": bool(evidence.get("copperOverlap")),
        "annotationMode": payload.get("annotationMode", ""),
        "annotation": payload.get("annotation"),
        "capture": payload,
    }


def wait_for_pcb_document(
    cli_path: str,
    session_id: str,
    run_root: Path,
    timeout: int,
) -> dict[str, Any]:
    probe_path = run_root / "probe-pcb-ready.js"
    probe_path.write_text(
        """
const asList = result => Array.isArray(result)
  ? result
  : (result && Array.isArray(result.value) ? result.value : []);
let schematics = [];
try {
  schematics = asList(await eda.dmt_Schematic.getAllSchematicsInfo());
} catch (error) {}
const pcbResult = await eda.dmt_Pcb.getAllPcbsInfo();
const pcbs = asList(pcbResult);
return {
  schematicCount: schematics.length,
  pcbCount: pcbs.length,
  parentPcbCount: pcbs.filter(
    item => item && item.parentBoardName
  ).length,
  pcbNames: pcbs.slice(0, 4).map(
    item => String(item && (item.name || item.title) || "")
  )
};
""".strip() + "\n",
        encoding="utf-8",
    )
    attempts = max(20, min(60, int(timeout / 5)))
    last_probe: dict[str, Any] = {}
    last_error = ""
    log("等待 headless 会话加载 PCB 文档...")
    for attempt in range(attempts):
        try:
            response = runner.run_windows_cli(
                cli_path,
                [
                    "invoke",
                    "--session",
                    session_id,
                    "--timeout",
                    "10000",
                    "--code-file",
                    runner.to_windows_path(probe_path),
                ],
                timeout=20,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(
                "EDA PCB readiness probe timed out"
            ) from error
        except Exception as error:  # noqa: BLE001
            last_error = str(error)
            if attempt + 1 < attempts:
                time.sleep(0.5)
            continue
        value = response.get("value")
        if isinstance(value, dict):
            last_probe = value
            if int(value.get("pcbCount") or 0) > 0:
                log(
                    f"PCB 文档已就绪: "
                    f"count={value.get('pcbCount')}, "
                    f"schematics={value.get('schematicCount')}"
                )
                return value
        if attempt == 0 or (attempt + 1) % 10 == 0:
            log(
                f"仍在等待 PCB 文档: "
                f"{json.dumps(last_probe, ensure_ascii=False)}"
            )
        if attempt + 1 < attempts:
            time.sleep(0.5)
    raise RuntimeError(
        "EDA session did not load any PCB document: "
        + json.dumps(last_probe, ensure_ascii=False)
        + (f"; last error: {last_error}" if last_error else "")
    )


def copy_for_reference(
    layout: runner.ProjectLayout,
    run_root: Path,
    token: str,
) -> runner.ProjectLayout:
    if layout.kind == "epro2":
        return runner.convert_epro2_to_eprj3(
            layout,
            run_root / "converted-source",
            f"source_{token}",
        )
    new_index = runner.prepare_project_copy(
        layout,
        run_root / "copied-source",
        f"source_{token}",
    )
    return runner.ProjectLayout(
        kind="eprj3",
        source_root=new_index.parent,
        index_path=new_index,
        schematic_name=layout.schematic_name,
        page_name=layout.page_name,
        sheet_uuid=layout.sheet_uuid,
        source_relpath=layout.source_relpath,
    )


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# 强电/弱电自动基准板报告",
        "",
        f"- 生成时间："
        f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(report['generatedAtUnix']))}",
        f"- 工程：`{report['project']['sourcePath']}`",
        f"- 源工程保持不变：`{summary['sourceUnchanged']}`",
        f"- 会话关闭：`{summary['sessionClosed']}`",
        f"- 结果：`{'passed' if summary['passed'] else 'failed'}`",
        "",
        "## 模式结果",
        "",
        "| 模式 | 结果 | 违规对象对 | 跨层跳过 | 聚合问题 | 重叠对象对 |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for mode in ("projected", "same-layer"):
        result = report["modes"][mode]
        observed = result["observed"]
        lines.append(
            "| "
            + " | ".join([
                mode,
                "passed" if result["passed"] else "failed",
                str(observed.get("violatingPairs")),
                str(observed.get("layerSkippedPairs")),
                str(observed.get("groupCount")),
                str(observed.get("overlappingPairs")),
            ])
            + " |"
        )
    visual_section = report.get("visualEvidence")
    if isinstance(visual_section, dict):
        visual_items = visual_section.get("items")
        if isinstance(visual_items, dict) and visual_items:
            lines.extend(["", "## 视觉证据", ""])
            for mode in ("projected", "same-layer"):
                item = visual_items.get(mode)
                if not isinstance(item, dict):
                    continue
                if not item.get("captured"):
                    lines.append(
                        f"- `{mode}`：未生成截图"
                        f"（{item.get('reason', 'unknown reason')}）。"
                    )
                    continue
                image_file = str(item.get("imageFile") or "")
                lines.extend([
                    f"### {mode}",
                    "",
                    f"![{mode} 强电弱电安全证据]({image_file})",
                    "",
                    f"- 强电网络：`{item.get('highVoltageNet', '')}`",
                    f"- 弱电网络：`{item.get('lowVoltageNet', '')}`",
                    f"- 铜边间距：`{item.get('copperEdgeGapMm')} mm`",
                    f"- 要求间距：`{item.get('requiredClearanceMm')} mm`",
                    f"- 是否重叠：`{item.get('copperOverlap')}`",
                    f"- 标注模式：`{item.get('annotationMode', '')}`",
                    "",
                ])
    lines.extend(["", "## 失败项", ""])
    failures = [
        failure
        for mode in ("projected", "same-layer")
        for failure in report["modes"][mode]["failures"]
    ]
    if not failures:
        lines.append("无。")
    else:
        for failure in failures:
            lines.append(
                f"- `{failure['name']}`：预期 "
                f"`{failure['expected']}`，实际 `{failure['actual']}`"
            )
    lines.extend([
        "",
        "## 说明",
        "",
        "- 本测试在临时工程副本中自动创建已知几何，不修改源工程。",
        "- 临时对象包含 1.0mm、2.5mm、2.6mm 同层间距、跨层交叉、MULTI 通孔焊盘、圆角矩形焊盘、过孔、90 度铜弧和真实重建覆铜。",
        "- 当前安装版 EasyEDA Pro 无法通过 create API 创建独立 NGON 焊盘；NGON 几何由 C++ 单测覆盖。",
        "- 该基准板用于验证检测器几何与图层模式，不代表真实产品安规认证。",
        "",
    ])
    return "\n".join(lines)


def parse_arguments(
    argv: list[str] | None = None,
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Automatically generate and evaluate a temporary "
            "high/low-voltage safety reference PCB"
        )
    )
    parser.add_argument(
        "project_path",
        nargs="?",
        default="",
        help=".eprj3 folder/index or .epro2 archive",
    )
    parser.add_argument("--schematic", default="")
    parser.add_argument("--page", default="")
    parser.add_argument("--cli", default="")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument(
        "--work-root",
        default="",
        help="Windows-accessible temporary directory root",
    )
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / "build" / "safety-reference-report"),
    )
    parser.add_argument(
        "--export-project",
        default="",
        help=(
            "Export the saved injected project to this directory for "
            "reuse in Studio"
        ),
    )
    parser.add_argument("--keep-workspace", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--visual-evidence",
        action="store_true",
        help="Capture annotated high/low-voltage evidence screenshots",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_arguments(argv)
    if not args.project_path:
        raise ValueError("project path is required")

    layout = runner.resolve_project_layout(
        args.project_path, args.schematic, args.page
    )
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:8].upper()
    nets = reference_nets(token)
    if args.dry_run:
        print(json.dumps({
            "mode": "dry-run",
            "project": str(layout.index_path),
            "nets": nets,
            "expected": {
                mode: expected_contract(mode, nets)
                for mode in ("projected", "same-layer")
            },
            "geometries": {
                "trackWidthMil": TRACK_WIDTH_MIL,
                "trackLengthMil": TRACK_LENGTH_MIL,
                "failGapMm": FAIL_GAP_MM,
                "midGapMm": MID_GAP_MM,
                "passGapMm": PASS_GAP_MM,
                "requiredClearanceMm": REQUIRED_CLEARANCE_MM,
                "throughHolePadLayer": 12,
                "trackLengths": 14,
                "pads": 2,
                "vias": 1,
                "arcs": 1,
                "pourBorders": 1,
            },
        }, ensure_ascii=False, indent=2))
        return 0

    cli_path = runner.discover_eda_cli(args.cli)
    work_parent = (
        Path(args.work_root).expanduser().resolve()
        if args.work_root
        else runner.default_work_root()
    )
    runner.ensure_safe_work_root(work_parent, layout)
    work_parent.mkdir(parents=True, exist_ok=True)
    run_root = work_parent / f"safety-reference-{token.lower()}"
    if run_root.exists():
        raise FileExistsError(run_root)

    source_before = runner.source_snapshot(layout)
    cleanup_errors: list[str] = []
    session_id = ""
    session_closed = False
    injection: dict[str, Any] = {}
    mode_results: dict[str, Any] = {}
    visual_evidence: dict[str, Any] = {}
    source_after = source_before
    execution_layout: Any = None
    exported_project = ""

    try:
        log(f"准备临时工程: {layout.index_path}")
        execution_layout = copy_for_reference(
            layout, run_root, token
        )
        log("打开 headless EDA 会话...")
        open_timeout = max(60, min(args.timeout, 180))
        opened = runner.run_windows_cli(
            cli_path,
            [
                "open",
                "--path",
                runner.to_windows_path(
                    execution_layout.index_path
                ),
                "--headless",
            ],
            timeout=open_timeout,
        )
        opened_value = opened.get("value")
        session_id = (
            str(opened_value.get("sessionId") or "")
            if isinstance(opened_value, dict)
            else ""
        )
        if not session_id:
            raise RuntimeError(
                "EDA open did not return a sessionId"
            )
        log(f"headless 会话已打开: {session_id}")

        wait_for_pcb_document(
            cli_path,
            session_id,
            run_root,
            args.timeout,
        )

        log("通过 EasyEDA API 注入已知几何对象...")
        injection_js = run_root / "inject-reference.js"
        injection_js.write_text(
            build_injection_js(nets), encoding="utf-8"
        )
        invoke_timeout = min(args.timeout, 180)
        invoked = runner.run_windows_cli(
            cli_path,
            [
                "invoke",
                "--session",
                session_id,
                "--timeout",
                str(invoke_timeout * 1000),
                "--code-file",
                runner.to_windows_path(injection_js),
            ],
            timeout=invoke_timeout + 30,
        )
        injected = invoked.get("value")
        if not isinstance(injected, dict):
            raise RuntimeError(
                "EDA reference injection returned no object"
            )
        injection = injected
        created = injection.get("created")
        if not isinstance(created, dict) or len(created) != 19:
            raise RuntimeError(
                "reference injection did not create the expected "
                f"19 objects: {created}"
            )
        log("已注入 19 个基准对象")
        log(
            "覆铜重建结果: "
            + json.dumps({
                "placementMode": injection.get(
                    "pourPlacementMode"
                ),
                "centerX": injection.get("pourCenterXMl"),
                "centerY": injection.get("pourCenterYMl"),
                "size": injection.get("pourSizeMil"),
                "fillCount": injection.get("pourFillCount"),
                "fillBBox": injection.get("pourFillBBox"),
            }, ensure_ascii=False)
        )

        for mode in ("projected", "same-layer"):
            rules_path = run_root / f"rules-{mode}.json"
            rules_path.write_text(
                json.dumps(
                    rules_for_mode(mode, nets),
                    ensure_ascii=False,
                    indent=2,
                ) + "\n",
                encoding="utf-8",
            )
            detection = run_detection(
                execution_layout,
                cli_path,
                session_id,
                rules_path,
                output_dir / f"detection-{mode}.json",
                args.timeout,
            )
            validation = validate_reference_report(
                mode, nets, detection
            )
            observed_pcb = detection.get("pcb", {})
            mode_results[mode] = {
                **validation,
                "observed": {
                    "layerMode": observed_pcb.get(
                        "highLowVoltageLayerMode"
                    ),
                    "layerAware": observed_pcb.get(
                        "highLowVoltageLayerAware"
                    ),
                    "layerSkippedPairs": observed_pcb.get(
                        "highLowVoltageLayerSkippedPairs"
                    ),
                    "analyzedPairs": observed_pcb.get(
                        "highLowVoltageAnalyzedPairs"
                    ),
                    "violatingPairs": observed_pcb.get(
                        "highLowVoltageViolatingPairs"
                    ),
                    "overlappingPairs": observed_pcb.get(
                        "highLowVoltageOverlappingPairs"
                    ),
                    "groupCount": observed_pcb.get(
                        "highLowVoltageGroupCount"
                    ),
                    "diagnostics": observed_pcb.get(
                        "highLowVoltageDiagnostics"
                    ),
                    "candidateCount": observed_pcb.get(
                        "highLowVoltageCandidateCount"
                    ),
                    "highObjects": observed_pcb.get(
                        "highLowVoltageHighObjects"
                    ),
                    "lowObjects": observed_pcb.get(
                        "highLowVoltageLowObjects"
                    ),
                    "excludedObjects": observed_pcb.get(
                        "highLowVoltageExcludedObjects"
                    ),
                    "unsupportedObjects": observed_pcb.get(
                        "highLowVoltageUnsupportedObjects"
                    ),
                },
                "detection": detection,
            }

        if args.visual_evidence:
            log("生成真实强电/弱电安全证据截图...")
            capture_context = resolve_capture_context(
                execution_layout,
                cli_path,
                session_id,
                args.timeout,
            )
            for mode in ("projected", "same-layer"):
                detection = mode_results[mode]["detection"]
                visual = capture_safety_visual(
                    detection,
                    capture_context,
                    run_root / f"visual-issue-{mode}.json",
                    output_dir / f"safety-evidence-{mode}.png",
                    cli_path,
                    args.timeout,
                )
                visual_evidence[mode] = visual
                mode_results[mode]["visualEvidence"] = visual
                if visual.get("captured"):
                    log(
                        f"{mode} 安全证据图已生成: "
                        f"{visual.get('imageFile')}"
                    )
                else:
                    log(
                        f"{mode} 未生成安全证据图: "
                        f"{visual.get('reason', 'unknown')}"
                    )
    finally:
        if session_id:
            log(f"关闭 headless 会话: {session_id}")
            try:
                runner.run_windows_cli(
                    cli_path,
                    [
                        "session",
                        "close",
                        "--session",
                        session_id,
                        "--destroy",
                    ],
                    timeout=60,
                )
                session_closed = True
                log("headless 会话已关闭")
            except Exception as error:  # noqa: BLE001
                cleanup_errors.append(str(error))

        if (
            args.export_project
            and execution_layout is not None
            and run_root.exists()
        ):
            log("导出强电/弱电安全演示板...")
            try:
                if not bool(injection.get("persistedToDisk")):
                    raise RuntimeError(
                        "EDA did not confirm saving injected geometry: "
                        + str(
                            injection.get("persistWarning")
                            or "unknown save error"
                        )
                    )
                destination = Path(
                    args.export_project
                ).expanduser().resolve()
                if destination.exists():
                    raise FileExistsError(
                        f"export destination already exists: "
                        f"{destination}"
                    )
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(
                    execution_layout.source_root,
                    destination,
                )
                missing_nets = set(nets.values())
                for exported_file in destination.rglob("*"):
                    if not exported_file.is_file():
                        continue
                    try:
                        if exported_file.stat().st_size > 50 * 1024 * 1024:
                            continue
                        exported_bytes = exported_file.read_bytes()
                    except OSError:
                        continue
                    for net_name in list(missing_nets):
                        if net_name.encode("utf-8") in exported_bytes:
                            missing_nets.remove(net_name)
                    if not missing_nets:
                        break
                if missing_nets:
                    shutil.rmtree(destination, ignore_errors=True)
                    raise RuntimeError(
                        "exported project is missing injected reference "
                        "nets: "
                        + ", ".join(sorted(missing_nets))
                    )
                index_candidates = sorted(
                    destination.glob("*.eprj3")
                )
                if len(index_candidates) == 1:
                    original_index = index_candidates[0]
                    desired_index = (
                        destination / f"{destination.name}.eprj3"
                    )
                    if original_index != desired_index:
                        try:
                            index_document = json.loads(
                                original_index.read_text(
                                    encoding="utf-8"
                                )
                            )
                            if isinstance(index_document, dict):
                                index_document["name"] = destination.name
                                desired_index.write_text(
                                    json.dumps(
                                        index_document,
                                        ensure_ascii=False,
                                        indent=2,
                                    ) + "\n",
                                    encoding="utf-8",
                                )
                                original_index.unlink()
                                exported_project = str(desired_index)
                            else:
                                exported_project = str(original_index)
                        except (
                            OSError,
                            UnicodeDecodeError,
                            json.JSONDecodeError,
                        ):
                            exported_project = str(original_index)
                    else:
                        exported_project = str(original_index)
                else:
                    exported_project = str(destination)
                log(
                    "强电/弱电安全演示板已导出: "
                    f"{exported_project}"
                )
            except Exception as error:  # noqa: BLE001
                cleanup_errors.append(
                    f"export project failed: {error}"
                )

        source_after = runner.source_snapshot(layout)
        if not args.keep_workspace and run_root.exists():
            log("清理临时工程副本...")
            try:
                shutil.rmtree(run_root)
                log("临时工程副本已清理")
            except OSError as error:
                cleanup_errors.append(str(error))

    source_unchanged = source_before == source_after
    modes_passed = (
        set(mode_results) == {"projected", "same-layer"}
        and all(item["passed"] for item in mode_results.values())
    )
    visual_requested = bool(args.visual_evidence)
    visual_captured = (
        visual_requested
        and set(visual_evidence) == {"projected", "same-layer"}
        and all(
            bool(item.get("captured"))
            for item in visual_evidence.values()
        )
    )
    report = {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAtUnix": int(time.time()),
        "project": {
            "kind": layout.kind,
            "sourcePath": str(layout.index_path),
            "schematicName": layout.schematic_name,
            "pageName": layout.page_name,
        },
        "reference": {
            "token": token,
            "nets": nets,
            "injection": injection,
        },
        "modes": mode_results,
        "visualEvidence": {
            "requested": visual_requested,
            "captured": visual_captured,
            "items": visual_evidence,
        },
        "summary": {
            "passed": (
                modes_passed
                and (not visual_requested or visual_captured)
                and source_unchanged
                and session_closed
                and not cleanup_errors
            ),
            "sourceUnchanged": source_unchanged,
            "sessionClosed": session_closed,
            "visualEvidenceCaptured": visual_captured,
        },
        "cleanup": {
            "errors": cleanup_errors,
            "keptWorkspace": (
                str(run_root)
                if args.keep_workspace and run_root.exists()
                else ""
            ),
            "exportedProject": exported_project,
        },
        "limitations": [
            "Reference geometry is generated only in a temporary project copy.",
            "The generated board tests detector geometry and layer rules; it is not a safety certification sample.",
            "POLYGON pads, special pad layer shapes, standalone NGON creation, and unmapped internal-plane pours are not covered by this generator.",
            "Gap assertions allow a 0.01mm tolerance for EDA coordinate grid snapping.",
            "Visual evidence is an annotated rendered-area screenshot, not a certification drawing.",
        ],
    }

    json_path = output_dir / "safety-reference-report.json"
    md_path = output_dir / "safety-reference-report.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_markdown(report), encoding="utf-8")

    summary_output = {
        "passed": report["summary"]["passed"],
        "sourceUnchanged": source_unchanged,
        "sessionClosed": session_closed,
        "cleanupErrors": cleanup_errors,
        "modes": {
            mode: {
                "passed": item["passed"],
                "observed": item["observed"],
                "failures": item["failures"],
            }
            for mode, item in mode_results.items()
        },
        "visualEvidence": report["visualEvidence"],
        "exportedProject": exported_project,
        "reportJson": str(json_path),
        "reportMarkdown": str(md_path),
    }
    print(json.dumps(summary_output, ensure_ascii=False, indent=2))
    return 0 if report["summary"]["passed"] else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"[safety-reference] {error}", file=sys.stderr)
        raise SystemExit(1)
