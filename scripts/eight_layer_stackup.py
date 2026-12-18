#!/usr/bin/env python3
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any


MM_PER_MIL = 0.0254
TRACK_WIDTH_MIL = 10.0
TRACK_LENGTH_MIL = 200.0
CLUSTER_SPACING_MIL = 1000.0
FAIL_GAP_MM = 1.0
REQUIRED_CLEARANCE_MM = 2.54
GAP_TOLERANCE_MM = 0.01

COPPER_LAYERS: tuple[tuple[int, str, str], ...] = (
    (1, "Top", "top"),
    (15, "Inner1", "inner1"),
    (16, "Inner2", "inner2"),
    (17, "Inner3", "inner3"),
    (18, "Inner4", "inner4"),
    (19, "Inner5", "inner5"),
    (20, "Inner6", "inner6"),
    (2, "Bottom", "bottom"),
)
INTERNAL_COPPER_IDS = frozenset(range(15, 47))
ACTIVE_INNER_IDS = frozenset({15, 16, 17, 18, 19, 20})
ACTIVE_COPPER_IDS = frozenset({1, 2, 15, 16, 17, 18, 19, 20})

CROSS_LAYER_CASES: tuple[tuple[str, str, int, str, str, int], ...] = (
    ("top", "Top", 1, "bottom", "Bottom", 2),
    ("inner1", "Inner1", 15, "inner6", "Inner6", 20),
    ("inner2", "Inner2", 16, "inner5", "Inner5", 19),
    ("inner3", "Inner3", 17, "inner4", "Inner4", 18),
)


def _physical_payload(
    material: str | None,
    thickness: float,
    permittivity: float | None,
    loss_tangent: float,
    z_index: int,
) -> dict[str, Any]:
    return {
        "material": material,
        "thickness": thickness,
        "permittivity": permittivity,
        "lossTangent": loss_tangent,
        "isKeepIsland": True,
        "zIndex": z_index,
    }


_RAW_STACK_ROWS: tuple[
    tuple[int, int, str | None, float, float | None, float], ...
] = (
    (3, 1, None, 0.0, None, 0.0),
    (7, 2, None, 0.0, None, 0.0),
    (5, 3, "", 0.394, 3.3, 0.02),
    (1, 4, None, 1.378, None, 0.0),
    (361, 5, "PP", 3.937, 4.2, 0.02),
    (15, 6, None, 1.378, None, 0.0),
    (362, 7, "FR4", 11.811, 4.5, 0.02),
    (16, 8, None, 1.378, None, 0.0),
    (363, 9, "PP", 3.937, 4.2, 0.02),
    (17, 10, None, 1.378, None, 0.0),
    (364, 11, "FR4", 11.811, 4.5, 0.02),
    (18, 12, None, 1.378, None, 0.0),
    (365, 13, "PP", 3.937, 4.2, 0.02),
    (19, 14, None, 1.378, None, 0.0),
    (366, 15, "FR4", 11.811, 4.5, 0.02),
    (20, 16, None, 1.378, None, 0.0),
    (367, 17, "PP", 3.937, 4.2, 0.02),
    (2, 18, None, 1.378, None, 0.0),
    (6, 19, "", 0.394, 3.3, 0.02),
    (8, 20, None, 0.0, None, 0.0),
    (4, 21, None, 0.0, None, 0.0),
)

STACK_ROWS: tuple[dict[str, Any], ...] = tuple(
    {
        "layerId": layer_id,
        "zIndex": z_index,
        "payload": _physical_payload(
            material,
            thickness,
            permittivity,
            loss_tangent,
            z_index,
        ),
    }
    for (
        layer_id,
        z_index,
        material,
        thickness,
        permittivity,
        loss_tangent,
    ) in _RAW_STACK_ROWS
)
STACK_BY_ID = {row["layerId"]: row for row in STACK_ROWS}
EXPECTED_PHYSICAL_ORDER = tuple(
    row["layerId"] for row in sorted(STACK_ROWS, key=lambda row: row["zIndex"])
)
EXPECTED_COPPER_ORDER = tuple(
    layer_id
    for layer_id in EXPECTED_PHYSICAL_ORDER
    if layer_id in ACTIVE_COPPER_IDS
)
EXPECTED_DIELECTRIC_ORDER = (361, 362, 363, 364, 365, 366, 367)
EXPECTED_TOTAL_THICKNESS_MIL = 62.993
EXPECTED_TOTAL_THICKNESS_MM = 1.6000222


def _line_ending(raw: str) -> str:
    if raw.endswith("\r\n"):
        return "\r\n"
    if raw.endswith("\n"):
        return "\n"
    if raw.endswith("\r"):
        return "\r"
    return ""


def _strip_line_ending(raw: str) -> str:
    ending = _line_ending(raw)
    return raw[: -len(ending)] if ending else raw


def _parse_record(raw: str) -> dict[str, Any] | None:
    line = _strip_line_ending(raw)
    if "||" not in line:
        return None
    head_text, payload_text = line.split("||", 1)
    if payload_text.endswith("|"):
        payload_text = payload_text[:-1]
    try:
        head = json.loads(head_text)
        payload = json.loads(payload_text)
    except json.JSONDecodeError:
        return None
    if not isinstance(head, dict):
        return None
    return {
        "head": head,
        "payload": payload,
        "newline": _line_ending(raw),
    }


def _record_numeric_id(head: dict[str, Any]) -> int:
    value = head.get("id")
    if isinstance(value, str):
        parts = json.loads(value)
    elif isinstance(value, list):
        parts = value
    else:
        raise ValueError(f"unsupported record id: {value!r}")
    if not isinstance(parts, list) or len(parts) < 2:
        raise ValueError(f"invalid record id: {parts!r}")
    return int(parts[1])


def _set_record_id(
    head: dict[str, Any],
    record_type: str,
    numeric_id: int,
) -> None:
    value = head.get("id")
    if isinstance(value, str):
        head["id"] = json.dumps(
            [record_type, numeric_id],
            ensure_ascii=False,
            separators=(",", ":"),
        )
    elif isinstance(value, list):
        head["id"] = [record_type, numeric_id]
    else:
        raise ValueError(f"unsupported record id: {value!r}")


def _serialize_record(
    head: dict[str, Any],
    payload: Any,
    newline: str,
) -> str:
    return (
        json.dumps(head, ensure_ascii=False, separators=(",", ":"))
        + "||"
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        + "|"
        + newline
    )


def _load_blocks(
    raw_text: str,
) -> tuple[list[str], list[dict[str, Any]]]:
    prefix: list[str] = []
    blocks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for raw in raw_text.splitlines(keepends=True):
        record = _parse_record(raw)
        if record is None:
            if current is None:
                prefix.append(raw)
            else:
                current["lines"].append({"raw": raw, "record": None})
            continue

        head = record["head"]
        payload = record["payload"]
        if head.get("type") == "DOCHEAD":
            current = {
                "docType": str(
                    payload.get("docType", "")
                    if isinstance(payload, dict)
                    else ""
                ),
                "headerRaw": raw,
                "header": record,
                "lines": [],
            }
            blocks.append(current)
            continue

        if current is None:
            prefix.append(raw)
        else:
            current["lines"].append({"raw": raw, "record": record})

    return prefix, blocks


def _inspect_document_stack(block: dict[str, Any]) -> dict[str, Any]:
    layer_map: dict[int, dict[str, Any]] = {}
    physical_map: dict[int, dict[str, Any]] = {}

    for entry in block["lines"]:
        record = entry.get("record")
        if not record:
            continue
        head = record["head"]
        payload = record["payload"]
        record_type = str(head.get("type") or "")
        if record_type == "LAYER" and isinstance(payload, dict):
            layer_id = _record_numeric_id(head)
            layer_map[layer_id] = payload
        elif record_type == "LAYER_PHYS" and isinstance(payload, dict):
            layer_id = _record_numeric_id(head)
            physical_map[layer_id] = payload

    active_copper_layers = sorted(
        layer_id
        for layer_id, payload in layer_map.items()
        if (
            payload.get("layerType") in {"TOP", "BOTTOM"}
            and payload.get("use")
        )
        or (
            payload.get("layerType") == "SIGNAL"
            and payload.get("use")
        )
    )
    active_signal_layers = sorted(
        layer_id
        for layer_id, payload in layer_map.items()
        if payload.get("layerType") == "SIGNAL"
        and payload.get("use")
    )
    substrate_ids = {
        layer_id
        for layer_id, payload in layer_map.items()
        if payload.get("layerType") == "SUBSTRATE"
    }

    physical_order = [
        layer_id
        for layer_id, _ in sorted(
            physical_map.items(),
            key=lambda item: int(item[1].get("zIndex", 0)),
        )
    ]
    copper_order = [
        layer_id
        for layer_id in physical_order
        if layer_id in set(active_copper_layers)
    ]
    dielectric_order = [
        layer_id
        for layer_id in physical_order
        if layer_id in substrate_ids
    ]
    total_thickness_mil = sum(
        float(payload.get("thickness") or 0.0)
        for payload in physical_map.values()
    )

    header_payload = block["header"]["payload"]
    uuid = (
        str(header_payload.get("uuid") or "")
        if isinstance(header_payload, dict)
        else ""
    )
    return {
        "uuid": uuid,
        "activeCopperLayers": active_copper_layers,
        "activeSignalLayers": active_signal_layers,
        "layerCount": len(copper_order),
        "physicalOrder": physical_order,
        "copperOrder": copper_order,
        "dielectricOrder": dielectric_order,
        "layerPhysCount": len(physical_map),
        "totalThicknessMil": round(total_thickness_mil, 6),
        "totalThicknessMm": round(
            total_thickness_mil * MM_PER_MIL, 6
        ),
    }


def inspect_epcb2_stackup(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    raw_text = file_path.read_text(encoding="utf-8")
    _, blocks = _load_blocks(raw_text)
    documents = [
        _inspect_document_stack(block)
        for block in blocks
        if block["docType"] == "PCB"
    ]
    return {
        "path": str(file_path),
        "pcbDocumentCount": len(documents),
        "documents": documents,
    }


def validate_stackup_summary(summary: dict[str, Any]) -> None:
    if summary.get("layerCount") != 8:
        raise RuntimeError(
            f"expected 8 copper layers, got {summary.get('layerCount')}"
        )
    if summary.get("activeCopperLayers") != [
        1,
        2,
        15,
        16,
        17,
        18,
        19,
        20,
    ]:
        raise RuntimeError(
            "unexpected active copper layers: "
            + repr(summary.get("activeCopperLayers"))
        )
    if summary.get("activeSignalLayers") != [15, 16, 17, 18, 19, 20]:
        raise RuntimeError(
            "unexpected active signal layers: "
            + repr(summary.get("activeSignalLayers"))
        )
    if tuple(summary.get("physicalOrder") or ()) != EXPECTED_PHYSICAL_ORDER:
        raise RuntimeError(
            "unexpected physical stack order: "
            + repr(summary.get("physicalOrder"))
        )
    if tuple(summary.get("copperOrder") or ()) != EXPECTED_COPPER_ORDER:
        raise RuntimeError(
            "unexpected copper layer order: "
            + repr(summary.get("copperOrder"))
        )
    if tuple(summary.get("dielectricOrder") or ()) != EXPECTED_DIELECTRIC_ORDER:
        raise RuntimeError(
            "unexpected dielectric order: "
            + repr(summary.get("dielectricOrder"))
        )
    if summary.get("layerPhysCount") != 21:
        raise RuntimeError(
            "expected 21 physical stack records, got "
            + str(summary.get("layerPhysCount"))
        )
    actual_mm = float(summary.get("totalThicknessMm") or 0.0)
    if abs(actual_mm - EXPECTED_TOTAL_THICKNESS_MM) > 0.002:
        raise RuntimeError(
            f"unexpected stack thickness: {actual_mm} mm"
        )


def patch_epcb2_stackup(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    raw_text = file_path.read_text(encoding="utf-8")
    prefix, blocks = _load_blocks(raw_text)
    patched_documents = 0
    patched_at_least_one = False

    for block in blocks:
        if block["docType"] != "PCB":
            continue
        patched_documents += 1
        patched_at_least_one = True

        max_ticket = 0
        template_head: dict[str, Any] | None = None
        template_newline = "\n"
        existing_physical_ids: set[int] = set()

        for entry in block["lines"]:
            record = entry.get("record")
            if not record:
                continue
            head = record["head"]
            payload = record["payload"]
            record_type = str(head.get("type") or "")
            try:
                ticket = int(head.get("ticket", 0))
            except (TypeError, ValueError):
                ticket = 0
            max_ticket = max(max_ticket, ticket)

            if record_type == "LAYER" and isinstance(payload, dict):
                layer_id = _record_numeric_id(head)
                layer_type = payload.get("layerType")
                if layer_type == "SIGNAL" and layer_id in INTERNAL_COPPER_IDS:
                    active = layer_id in ACTIVE_INNER_IDS
                    changed = (
                        bool(payload.get("use")) != active
                        or bool(payload.get("show")) != active
                    )
                    payload["use"] = active
                    payload["show"] = active
                    if changed:
                        entry["raw"] = _serialize_record(
                            head, payload, record["newline"]
                        )
                elif layer_type in {"TOP", "BOTTOM"} and layer_id in {1, 2}:
                    changed = (
                        payload.get("use") is not True
                        or payload.get("show") is not True
                    )
                    payload["use"] = True
                    payload["show"] = True
                    if changed:
                        entry["raw"] = _serialize_record(
                            head, payload, record["newline"]
                        )
                continue

            if record_type == "LAYER_PHYS":
                if template_head is None:
                    template_head = copy.deepcopy(head)
                    template_newline = record["newline"] or "\n"
                layer_id = _record_numeric_id(head)
                if layer_id not in STACK_BY_ID:
                    continue
                payload = copy.deepcopy(
                    STACK_BY_ID[layer_id]["payload"]
                )
                entry["raw"] = _serialize_record(
                    head, payload, record["newline"]
                )
                existing_physical_ids.add(layer_id)

        if template_head is None:
            raise RuntimeError(
                f"PCB document has no LAYER_PHYS template: {file_path}"
            )

        missing_rows = [
            row
            for row in STACK_ROWS
            if row["layerId"] not in existing_physical_ids
        ]
        if missing_rows and block["lines"]:
            last_entry = block["lines"][-1]
            if not _line_ending(last_entry["raw"]):
                last_entry["raw"] += template_newline
        for offset, row in enumerate(missing_rows, start=1):
            head = copy.deepcopy(template_head)
            head["ticket"] = max_ticket + offset
            _set_record_id(head, "LAYER_PHYS", row["layerId"])
            payload = copy.deepcopy(row["payload"])
            block["lines"].append({
                "raw": _serialize_record(
                    head, payload, template_newline
                ),
                "record": {
                    "head": head,
                    "payload": payload,
                    "newline": template_newline,
                },
            })

    if not patched_at_least_one:
        raise RuntimeError(
            f"no PCB document found in project file: {file_path}"
        )

    output = list(prefix)
    for block in blocks:
        output.append(block["headerRaw"])
        output.extend(entry["raw"] for entry in block["lines"])
    file_path.write_text("".join(output), encoding="utf-8")

    inspection = inspect_epcb2_stackup(file_path)
    if inspection["pcbDocumentCount"] != patched_documents:
        raise RuntimeError("PCB document count changed while patching")
    for summary in inspection["documents"]:
        validate_stackup_summary(summary)
    return {
        **inspection,
        "patchedDocs": patched_documents,
    }


def build_cases(token: str) -> dict[str, Any]:
    clean_token = str(token or "").strip().upper() or "REF"
    same_layer: list[dict[str, Any]] = []
    for layer_id, layer_name, tag in COPPER_LAYERS:
        tag_upper = tag.upper()
        same_layer.append({
            "caseId": f"same-{tag}",
            "layerId": layer_id,
            "layerName": layer_name,
            "highNet": f"EDA8_HV_{clean_token}_S_{tag_upper}",
            "lowNet": f"EDA8_LV_{clean_token}_S_{tag_upper}",
            "highKey": f"same_{tag}_high",
            "lowKey": f"same_{tag}_low",
        })

    cross_layer: list[dict[str, Any]] = []
    for index, (
        high_tag,
        high_name,
        high_id,
        low_tag,
        low_name,
        low_id,
    ) in enumerate(CROSS_LAYER_CASES, start=1):
        cross_layer.append({
            "caseId": f"cross-{index}",
            "highLayerId": high_id,
            "highLayerName": high_name,
            "lowLayerId": low_id,
            "lowLayerName": low_name,
            "highNet": (
                f"EDA8_HV_{clean_token}_X{index}_{high_tag.upper()}"
            ),
            "lowNet": (
                f"EDA8_LV_{clean_token}_X{index}_{low_tag.upper()}"
            ),
            "highKey": f"cross_x{index}_high",
            "lowKey": f"cross_x{index}_low",
        })

    high_nets = [
        item["highNet"] for item in same_layer + cross_layer
    ]
    low_nets = [
        item["lowNet"] for item in same_layer + cross_layer
    ]
    return {
        "token": clean_token,
        "sameLayer": same_layer,
        "crossLayer": cross_layer,
        "highNets": high_nets,
        "lowNets": low_nets,
        "trackWidthMil": TRACK_WIDTH_MIL,
        "trackLengthMil": TRACK_LENGTH_MIL,
        "clusterSpacingMil": CLUSTER_SPACING_MIL,
        "failGapMm": FAIL_GAP_MM,
        "requiredClearanceMm": REQUIRED_CLEARANCE_MM,
    }


def build_injection_js(cases: dict[str, Any]) -> str:
    config = json.dumps(cases, ensure_ascii=False)
    width = float(cases["trackWidthMil"])
    length = float(cases["trackLengthMil"])
    gap_fail = float(cases["failGapMm"])
    spacing = float(cases["clusterSpacingMil"])
    return f"""
const config = {config};
const mm = value => value / {MM_PER_MIL};
const width = {width};
const length = {length};
const gapFail = mm({gap_fail});
const clusterSpacing = {spacing};

const asList = result => Array.isArray(result)
  ? result
  : (result && Array.isArray(result.value) ? result.value : []);

const pcbResult = await eda.dmt_Pcb.getAllPcbsInfo();
const allPcbs = asList(pcbResult);
const boardPcbs = allPcbs.filter(item => item && item.parentBoardName);
const pcbs = boardPcbs.length ? boardPcbs : allPcbs;
if (!pcbs.length) {{
  throw new Error(
    "No PCB document found; getAllPcbsInfo=" + JSON.stringify(pcbResult)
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
const createdLayers = {{}};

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
  if (!item) throw new Error("create line returned undefined: " + key);
  created[key] = String(item.getState_PrimitiveId());
  createdLayers[key] = String(layer);
  return item;
}};

let clusterIndex = 0;
for (const item of config.sameLayer) {{
  const x = baseX + clusterIndex * clusterSpacing;
  const y = baseY;
  const lowY = y + width + gapFail;
  await addLine(
    item.highKey, item.highNet, item.layerId,
    x, y, x + length, y
  );
  await addLine(
    item.lowKey, item.lowNet, item.layerId,
    x, lowY, x + length, lowY
  );
  clusterIndex += 1;
}}

for (const item of config.crossLayer) {{
  const x = baseX + clusterIndex * clusterSpacing;
  const y = baseY;
  await addLine(
    item.highKey, item.highNet, item.highLayerId,
    x, y, x + length, y
  );
  await addLine(
    item.lowKey, item.lowNet, item.lowLayerId,
    x + length / 2, y - length / 2,
    x + length / 2, y + length / 2
  );
  clusterIndex += 1;
}}

let persistedToDisk = false;
let persistWarning = "";
try {{
  if (eda.pcb_Document && typeof eda.pcb_Document.save === "function") {{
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
  !persistedToDisk &&
  eda.dmt_Project &&
  typeof eda.dmt_Project.save === "function"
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
  baseX,
  baseY,
  clusterCount: clusterIndex,
  sameLayerCount: config.sameLayer.length,
  crossLayerCount: config.crossLayer.length,
  trackWidthMil: width,
  trackLengthMil: length,
  gapFailMm: {gap_fail},
  created,
  createdLayers,
  persistedToDisk,
  persistWarning
}};
"""


def rules_for_mode(
    mode: str,
    cases: dict[str, Any],
) -> dict[str, Any]:
    if mode not in {"projected", "same-layer"}:
        raise ValueError(f"unsupported layer mode: {mode}")
    return {
        "highLowVoltage": {
            "enabled": True,
            "clearanceMm": REQUIRED_CLEARANCE_MM,
            "layerMode": mode,
            "highVoltageNetPatterns": list(cases["highNets"]),
            "lowVoltageNetPatterns": list(cases["lowNets"]),
            "excludedDesignatorPatterns": [],
            "excludedComponentPatterns": [],
        }
    }


def _issue_key(high_net: Any, low_net: Any) -> tuple[str, str]:
    return (
        str(high_net or "").strip().upper(),
        str(low_net or "").strip().upper(),
    )


def validate_detection(
    mode: str,
    cases: dict[str, Any],
    detection: dict[str, Any],
) -> dict[str, Any]:
    if mode == "projected":
        expected_pcb = {
            "layerMode": "projected",
            "layerAware": False,
            "layerSkippedPairs": 0,
            "analyzedPairs": 12,
            "violatingPairs": 12,
            "overlappingPairs": 4,
            "groupCount": 12,
            "diagnostics": 12,
            "candidateCount": 24,
            "highObjects": 12,
            "lowObjects": 12,
            "excludedObjects": 0,
            "unsupportedObjects": 0,
        }
    elif mode == "same-layer":
        expected_pcb = {
            "layerMode": "same-layer",
            "layerAware": True,
            "layerSkippedPairs": 4,
            "analyzedPairs": 8,
            "violatingPairs": 8,
            "overlappingPairs": 0,
            "groupCount": 8,
            "diagnostics": 8,
            "candidateCount": 24,
            "highObjects": 12,
            "lowObjects": 12,
            "excludedObjects": 0,
            "unsupportedObjects": 0,
        }
    else:
        raise ValueError(f"unsupported layer mode: {mode}")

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

    def close_mm(actual: Any, expected: float) -> bool:
        try:
            return abs(float(actual) - expected) <= GAP_TOLERANCE_MM
        except (TypeError, ValueError):
            return False

    pcb = detection.get("pcb")
    if not isinstance(pcb, dict):
        pcb = {}
    field_map = {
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
    for name, field in field_map.items():
        add_check(
            f"pcb.{field}",
            expected_pcb[name],
            pcb.get(field),
        )
    add_check(
        "pcb.highLowVoltageCheckPerformed",
        True,
        pcb.get("highLowVoltageCheckPerformed"),
    )
    add_check(
        "pcb.highLowVoltagePourCheck",
        "included",
        pcb.get("highLowVoltagePourCheck"),
    )

    safety_issues = [
        item
        for item in detection.get("issues", [])
        if isinstance(item, dict)
        and item.get("code") == "HIGH_LOW_VOLTAGE_CLEARANCE"
    ]
    add_check(
        "issueCount",
        expected_pcb["diagnostics"],
        len(safety_issues),
    )

    observed: dict[tuple[str, str], dict[str, Any]] = {}
    for issue in safety_issues:
        evidence = issue.get("evidence")
        if not isinstance(evidence, dict):
            continue
        key = _issue_key(
            evidence.get("highVoltageNet"),
            evidence.get("lowVoltageNet"),
        )
        observed[key] = {"issue": issue, "evidence": evidence}

    observed_layer_ids: set[str] = set()
    for case in cases["sameLayer"]:
        key = _issue_key(case["highNet"], case["lowNet"])
        match = observed.get(key)
        add_check(f"{case['caseId']}.issuePresent", True, match is not None)
        if match is None:
            continue
        issue = match["issue"]
        evidence = match["evidence"]
        high = evidence.get("highVoltageObject") or {}
        low = evidence.get("lowVoltageObject") or {}
        high_layer = str(high.get("layer", ""))
        low_layer = str(low.get("layer", ""))
        observed_layer_ids.update([high_layer, low_layer])
        add_check(
            f"{case['caseId']}.highLayer",
            str(case["layerId"]),
            high_layer,
        )
        add_check(
            f"{case['caseId']}.lowLayer",
            str(case["layerId"]),
            low_layer,
        )
        add_check(
            f"{case['caseId']}.copperOverlap",
            False,
            evidence.get("copperOverlap"),
        )
        add_check(
            f"{case['caseId']}.copperEdgeGapMm",
            FAIL_GAP_MM,
            evidence.get("copperEdgeGapMm"),
            close_mm(evidence.get("copperEdgeGapMm"), FAIL_GAP_MM),
        )
        add_check(
            f"{case['caseId']}.layerMode",
            mode,
            evidence.get("layerMode"),
        )
        add_check(
            f"{case['caseId']}.layerAware",
            mode == "same-layer",
            evidence.get("layerAware"),
        )
        add_check(
            f"{case['caseId']}.prototypeAllowed",
            False,
            evidence.get("prototypeAllowed"),
        )
        add_check(
            f"{case['caseId']}.policyLevel",
            "refuse",
            (issue.get("policy") or {}).get("level"),
        )

    for case in cases["crossLayer"]:
        key = _issue_key(case["highNet"], case["lowNet"])
        match = observed.get(key)
        if mode == "same-layer":
            add_check(
                f"{case['caseId']}.issueSkipped",
                False,
                match is not None,
            )
            continue
        add_check(f"{case['caseId']}.issuePresent", True, match is not None)
        if match is None:
            continue
        issue = match["issue"]
        evidence = match["evidence"]
        high = evidence.get("highVoltageObject") or {}
        low = evidence.get("lowVoltageObject") or {}
        add_check(
            f"{case['caseId']}.highLayer",
            str(case["highLayerId"]),
            str(high.get("layer", "")),
        )
        add_check(
            f"{case['caseId']}.lowLayer",
            str(case["lowLayerId"]),
            str(low.get("layer", "")),
        )
        add_check(
            f"{case['caseId']}.copperOverlap",
            True,
            evidence.get("copperOverlap"),
        )
        add_check(
            f"{case['caseId']}.layerMode",
            mode,
            evidence.get("layerMode"),
        )
        add_check(
            f"{case['caseId']}.layerAware",
            False,
            evidence.get("layerAware"),
        )
        add_check(
            f"{case['caseId']}.prototypeAllowed",
            False,
            evidence.get("prototypeAllowed"),
        )
        add_check(
            f"{case['caseId']}.policyLevel",
            "refuse",
            (issue.get("policy") or {}).get("level"),
        )

    for layer_id, layer_name, _ in COPPER_LAYERS:
        add_check(
            f"layer.{layer_id}.{layer_name}.observed",
            True,
            str(layer_id) in observed_layer_ids,
        )

    failures = [item for item in checks if not item["passed"]]
    return {
        "mode": mode,
        "passed": not failures,
        "summary": {
            "expected": expected_pcb,
            "observed": {
                "layerMode": pcb.get("highLowVoltageLayerMode"),
                "layerAware": pcb.get("highLowVoltageLayerAware"),
                "layerSkippedPairs": pcb.get(
                    "highLowVoltageLayerSkippedPairs"
                ),
                "analyzedPairs": pcb.get(
                    "highLowVoltageAnalyzedPairs"
                ),
                "violatingPairs": pcb.get(
                    "highLowVoltageViolatingPairs"
                ),
                "overlappingPairs": pcb.get(
                    "highLowVoltageOverlappingPairs"
                ),
                "groupCount": pcb.get("highLowVoltageGroupCount"),
                "diagnostics": pcb.get(
                    "highLowVoltageDiagnostics"
                ),
                "candidateCount": pcb.get(
                    "highLowVoltageCandidateCount"
                ),
                "highObjects": pcb.get(
                    "highLowVoltageHighObjects"
                ),
                "lowObjects": pcb.get(
                    "highLowVoltageLowObjects"
                ),
                "excludedObjects": pcb.get(
                    "highLowVoltageExcludedObjects"
                ),
                "unsupportedObjects": pcb.get(
                    "highLowVoltageUnsupportedObjects"
                ),
                "issueCount": len(safety_issues),
                "observedLayers": sorted(
                    observed_layer_ids,
                    key=lambda value: int(value)
                    if str(value).isdigit()
                    else value,
                ),
            },
        },
        "checks": checks,
        "failures": failures,
    }


def render_markdown(report: dict[str, Any]) -> str:
    summary = report.get("summary") or {}
    stackup_docs: list[dict[str, Any]] = []
    for file_info in (report.get("stackup") or {}).get("files", []):
        stackup_docs.extend(file_info.get("documents") or [])

    lines = [
        "# 八层板生成与检测测试报告",
        "",
        f"- 生成时间：{report.get('generatedAt', '')}",
        f"- 结果：`{'passed' if summary.get('passed') else 'failed'}`",
        "- 源工程保持不变："
        f"`{summary.get('sourceUnchanged')}`",
        "- 会话关闭："
        f"`{summary.get('sessionClosed')}`",
        "",
        "## 八层叠层",
        "",
    ]

    if stackup_docs:
        doc = stackup_docs[0]
        lines.extend([
            f"- 铜层数量：`{doc.get('layerCount')}`",
            "- 铜层顺序：`"
            + " -> ".join(
                str(value) for value in doc.get("copperOrder", [])
            )
            + "`",
            "- 介电层顺序：`"
            + " -> ".join(
                str(value) for value in doc.get("dielectricOrder", [])
            )
            + "`",
            f"- 物理叠层记录：`{doc.get('layerPhysCount')}` 条",
            f"- 估算总厚度：`{doc.get('totalThicknessMm')} mm`",
        ])
    else:
        lines.append("- 无 PCB 文档叠层信息")

    lines.extend([
        "",
        "## 检测结果",
        "",
        "| 模式 | 通过 | 违规对象对 | 重叠对 | 跨层跳过 | 分组数 |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ])
    for mode in ("projected", "same-layer"):
        result = (report.get("modes") or {}).get(mode) or {}
        observed = (result.get("summary") or {}).get("observed") or {}
        lines.append(
            f"| `{mode}` | `{result.get('passed')}` | "
            f"{observed.get('violatingPairs')} | "
            f"{observed.get('overlappingPairs')} | "
            f"{observed.get('layerSkippedPairs')} | "
            f"{observed.get('groupCount')} |"
        )

    lines.extend([
        "",
        "## 用例",
        "",
        "- 同层间距：Top、Inner1、Inner2、Inner3、Inner4、Inner5、Inner6、Bottom，"
        "每个铜层各 1 组 1.00mm 违规间距。",
        "- 跨层投影：Top/Bottom、Inner1/Inner6、Inner2/Inner5、Inner3/Inner4，"
        "各 1 组投影重叠。",
        "",
        "## 输出",
        "",
        f"- 报告 JSON：`{report.get('reportJson', '')}`",
        f"- 检测结果目录：`{report.get('outputDir', '')}`",
        f"- 导出八层工程：`{report.get('exportedProject', '')}`",
        "",
        "## 边界",
        "",
        "- 该工程用于八层铜层识别、同层间距和跨层投影检测测试，不代表安规认证。",
        "- 当前生成器不设置盲孔/埋孔跨度，使用全层过孔与内层走线测试。",
        "- 叠层参数为测试夹具：8 层铜、7 层介质，总厚度约 1.60mm。",
    ])
    return "\n".join(lines) + "\n"
