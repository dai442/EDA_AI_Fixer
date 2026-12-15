#!/usr/bin/env python3
import sys
from pathlib import Path

source = Path(sys.argv[1]).read_text(encoding="utf-8")

required = [
    "eda.sch_SourcePin.setNoConnect",
    "eda.sch_SourcePrimitiveAttribute.addNetLabel",
    "eda.sch_SourcePrimitiveComponent.update",
    "eda.sch_SourcePrimitiveWire.remove",
    "eda.sys_FileManager.getProjectFile",
    "waitForPersistReady",
]
missing = [token for token in required if token not in source]
assert not missing, f"缺少源数据接口: {missing}"

forbidden = [
    "setState_NoConnected",
    "eda.sch_PrimitiveAttribute.createNetLabel",
    "asyncPin = pin.toAsync()",
]
present = [token for token in forbidden if token in source]
assert not present, f"仍存在画布写接口: {present}"

print("apply-plan source-data contract tests passed")
