#!/usr/bin/env python3
import importlib.util
import sys
from pathlib import Path

script = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location("detect_all", script)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

first = {
    "summary": {"issues": 2, "pcbDiagnostics": 1},
    "issues": [
        {"code": "MISSING_VALUE", "source": "component",
         "fingerprint": "component-fp"},
        {"code": "VIA_CLEARANCE_CONFLICT", "source": "pcb",
         "fingerprint": "via-fp"},
        {"code": "HIGH_LOW_VOLTAGE_CLEARANCE", "source": "pcb",
         "fingerprint": "rule=HIGH_LOW_VOLTAGE_CLEARANCE|net=220V|3V3"},
    ],
    "pcb": {
        "pcbName": "PCB0",
        "pcbUuid": "board-uuid-0",
        "pcbTotal": 2,
        "viaCount": 10,
        "diagnostics": 1,
        "diffPairDiagnostics": 1,
        "pouredGridFillCount": 2,
        "primitiveFillCount": 3,
        "primitiveFillUnsupportedCount": 0,
    },
    "design": {"nets": []},
}
second = {
    "summary": {"issues": 2, "pcbDiagnostics": 2},
    "issues": [
        {"code": "MISSING_VALUE", "source": "component",
         "fingerprint": "component-fp"},
        {"code": "DFM_VIA_IN_PAD", "source": "pcb-dfm",
         "fingerprint": "via-pad-fp"},
        {"code": "PCB_DECOUPLING_TOO_FAR", "source": "pcb-dfm",
         "fingerprint": "decoupling-fp"},
        {"code": "HIGH_LOW_VOLTAGE_CLEARANCE", "source": "pcb",
         "fingerprint": "rule=HIGH_LOW_VOLTAGE_CLEARANCE|net=220V|3V3"},
    ],
    "pcb": {
        "pcbName": "PCB1",
        "pcbUuid": "board-uuid-1",
        "pcbTotal": 2,
        "viaCount": 7,
        "diagnostics": 2,
        "diffPairDiagnostics": 1,
        "pouredGridFillCount": 1,
        "primitiveFillCount": 4,
        "primitiveFillUnsupportedCount": 1,
    },
    "design": {"nets": []},
}

merged = module.merge_detections([first, second])
assert merged["mode"] == "detect-all"
assert merged["pcb"]["pcbTotal"] == 2
assert merged["pcb"]["viaCount"] == 17
assert merged["pcb"]["diagnostics"] == 3
assert merged["pcb"]["diffPairDiagnostics"] == 2
assert merged["pcb"]["pouredGridFillCount"] == 3
assert merged["pcb"]["primitiveFillCount"] == 7
assert merged["pcb"]["primitiveFillUnsupportedCount"] == 1
assert merged["summary"]["pcbDiagnostics"] == 3
assert len(merged["issues"]) == 6
assert sum(1 for item in merged["issues"]
           if item["source"] == "component") == 1
assert {item["pcbName"] for item in merged["issues"]
        if item["source"] in module.PCB_SOURCES} == {"PCB0", "PCB1"}
pcb_issues = [
    item for item in merged["issues"]
    if item["source"] in module.PCB_SOURCES
]
fingerprints = [item["fingerprint"] for item in pcb_issues]
assert len(fingerprints) == len(set(fingerprints))
shared = [
    item for item in pcb_issues
    if item["code"] == "HIGH_LOW_VOLTAGE_CLEARANCE"
]
assert len(shared) == 2
assert {item["pcbUuid"] for item in shared} == {
    "board-uuid-0", "board-uuid-1",
}
assert {item["pcbScope"] for item in shared} == {
    "uuid:board-uuid-0", "uuid:board-uuid-1",
}
for item in shared:
    assert item["baseFingerprint"] == (
        "rule=HIGH_LOW_VOLTAGE_CLEARANCE|net=220V|3V3"
    )
    assert item["fingerprint"] == (
        f"pcb={item['pcbScope']}|{item['baseFingerprint']}"
    )
component = next(
    item for item in merged["issues"]
    if item["source"] == "component"
)
assert component["fingerprint"] == "component-fp"
assert module.pcb_fingerprint_scope(
    {"pcbName": "A|B"}, 0
) == "name:A%7CB:index:0"
assert module.pcb_fingerprint_scope({}, 2) == "index:2"

print("detect-all merge tests passed")
