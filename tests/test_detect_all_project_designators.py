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
sys.modules[spec.name] = module
spec.loader.exec_module(module)


def attr_line(ticket, record_id, key, value):
    return (
        json.dumps(
            {"type": "ATTR", "ticket": ticket, "id": record_id},
            separators=(",", ":"),
        )
        + "||"
        + json.dumps(
            {"key": key, "value": value},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "|"
    )


with tempfile.TemporaryDirectory() as temp:
    workspace = Path(temp)
    project = workspace / "folder-project"
    (project / "sch" / "A").mkdir(parents=True)
    (project / "sch" / "B").mkdir(parents=True)
    index = project / "folder-project.eprj3"
    index.write_text("{}\n", encoding="utf-8")
    (project / "sch" / "A" / "P1.esch2").write_text(
        "\n".join(
            [
                attr_line(1, "a1", "Designator", "U1"),
                attr_line(2, "a2", "Designator", "U?"),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (project / "sch" / "B" / "P1.esch2").write_text(
        "\n".join(
            [
                attr_line(3, "b1", "Designator", "C7"),
                attr_line(4, "b2", "Value", "10k"),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    assert module.project_designator_inventory(project) == ["C7", "U1"]
    assert module.project_designator_inventory(index) == ["C7", "U1"]

    archive = workspace / "archive.epro2"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("project2.json", "{}\n")
        zipped.writestr(
            "archive.epru",
            attr_line(1, "r1", "Designator", "R9") + "\n",
        )
    assert module.project_designator_inventory(archive) == ["R9"]

    result = {"ok": True, "issues": []}
    enriched = module.enrich_project_designators(result, project)
    assert enriched["projectDesignators"] == ["C7", "U1"]

print("detect-all project designator tests passed")
