#!/usr/bin/env python3
import importlib.util
import json
import sys
import tempfile
import zipfile
from pathlib import Path

script = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location("detect_all", script)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

lines = [
    '{"type":"DOCHEAD","ticket":1}||{"docType":"DEVICE","uuid":"dev-c3"}||',
    '{"type":"META","ticket":2,"id":"META"}||{"attributes":{"Value":"470uF","Name":"={Value}","Manufacturer Part":"SPZ1HM471G18O00RAXXX"}}||',
    '{"type":"DOCHEAD","ticket":3}||{"docType":"PCB","uuid":"pcb-1"}||',
    '{"type":"COMPONENT","ticket":4,"id":"comp-c3"}||{"x":1,"y":2}||',
    '{"type":"ATTR","ticket":5,"id":"a1"}||{"parentId":"comp-c3","key":"Designator","value":"C3"}||',
    '{"type":"ATTR","ticket":6,"id":"a2"}||{"parentId":"comp-c3","key":"Device","value":"dev-c3"}||',
]

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    archive = root / "demo.epro2"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("demo.epru", "\n".join(lines) + "\n")

    metadata = module.load_project_component_metadata(archive)
    assert metadata["C3"]["Value"] == "470uF", metadata
    assert metadata["C3"]["manufacturerPart"] == "SPZ1HM471G18O00RAXXX", metadata

    result = {
        "issues": [{
            "code": "PCB_ORPHAN_COMPONENT",
            "designator": "C3",
            "evidence": {"componentName": "={Value}"},
            "intentEvidence": {"componentName": "={Value}"},
        }]
    }
    module.enrich_pcb_orphan_metadata(result, archive)
    evidence = result["issues"][0]["evidence"]
    assert evidence["componentName"] == "470uF", evidence
    assert evidence["resolvedFromProjectArchive"] is True, evidence
    assert evidence["pcbProperties"]["manufacturerPart"] == "SPZ1HM471G18O00RAXXX", evidence
    assert evidence["pcbProperties"]["resolvedDisplayName"] == "470uF", evidence
    assert result["issues"][0]["intentEvidence"]["componentName"] == "470uF", result

    unpacked = root / "unpacked.eprj3"
    unpacked.mkdir()
    (unpacked / "pcb.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    metadata2 = module.load_project_component_metadata(unpacked)
    assert metadata2["C3"]["Value"] == "470uF", metadata2

print("project component metadata tests passed")
