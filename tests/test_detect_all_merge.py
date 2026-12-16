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
        {"code": "MISSING_VALUE", "source": "component"},
        {"code": "VIA_CLEARANCE_CONFLICT", "source": "pcb"},
    ],
    "pcb": {
        "pcbName": "PCB0",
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
        {"code": "MISSING_VALUE", "source": "component"},
        {"code": "DFM_VIA_IN_PAD", "source": "pcb-dfm"},
        {"code": "PCB_DECOUPLING_TOO_FAR", "source": "pcb-dfm"},
    ],
    "pcb": {
        "pcbName": "PCB1",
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
assert len(merged["issues"]) == 4
assert sum(1 for item in merged["issues"]
           if item["source"] == "component") == 1
assert {item["pcbName"] for item in merged["issues"]
        if item["source"] in module.PCB_SOURCES} == {"PCB0", "PCB1"}

print("detect-all merge tests passed")
