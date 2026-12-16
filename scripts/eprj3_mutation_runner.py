#!/usr/bin/env python3
"""Mutation evaluator for real .eprj3 folders and .epro2 archives.

The runner accepts any project path, or discovers the single project in the
current directory. It never edits the source project: temporary copies are
given unique names, injected with one log-level mutation, detected with
detect_all.py, and compared against a clean baseline.

Mutators use the documented EasyEDA V3 log rules:

* updates append the same outer type/id with a larger ticket;
* deletions append the same outer type/id with an empty string payload.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DETECT_ALL = ROOT / "scripts" / "detect_all.py"
SCHEMA_VERSION = "project-mutation-report-v1"
MUTATION_IDS = (
    "duplicate_designator",
    "unassigned_designator",
    "disconnect_connected_pin",
    "inject_dangling_wire",
    "inject_floating_wire",
)
ORDINARY_DESIGNATOR = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


@dataclass
class ProjectLayout:
    kind: str
    source_root: Path
    index_path: Path
    schematic_name: str
    page_name: str
    sheet_uuid: str
    source_relpath: Path

    @property
    def source_file(self) -> Path:
        return self.source_root / self.source_relpath

    @property
    def source_input(self) -> Path:
        if self.kind == "epro2":
            return self.index_path
        return self.source_root


@dataclass
class ParsedRecord:
    line_index: int
    outer: dict[str, Any]
    inner: dict[str, Any] | str | None
    ticket: int


@dataclass
class EffectiveRecord:
    outer: dict[str, Any]
    inner: dict[str, Any]
    ticket: int
    line_index: int


@dataclass
class ComponentInfo:
    component: EffectiveRecord
    designator_record: EffectiveRecord
    designator: str
    component_name: str


@dataclass
class DocumentView:
    path: Path
    raw_lines: list[str]
    newline: str
    doc_type: str
    doc_uuid: str
    insert_line: int
    max_ticket: int
    effective: dict[tuple[str, str], EffectiveRecord]
    components: list[ComponentInfo]
    line_records: list[EffectiveRecord]
    wire_records: dict[str, EffectiveRecord]
    attrs_by_parent: dict[str, list[EffectiveRecord]]


@dataclass
class MutationPlan:
    mutation_id: str
    description: str
    expected_codes: list[str]
    lines: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    expected_designator: str = ""
    expected_pin_number: str = ""
    expected_primitive_ids: list[str] = field(default_factory=list)
    skipped_reason: str = ""

    @property
    def planned(self) -> bool:
        return not self.skipped_reason and bool(self.lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.mutation_id,
            "description": self.description,
            "status": "planned" if self.planned else "skipped",
            "skipReason": self.skipped_reason,
            "expectedIssueCodes": self.expected_codes,
            "expectedDesignator": self.expected_designator,
            "expectedPinNumber": self.expected_pin_number,
            "appendedRecords": len(self.lines),
            "appendedLinePreview": self.lines[:8],
            "metadata": self.metadata,
        }


class TicketAllocator:
    def __init__(self, starting_ticket: int):
        self.current = int(starting_ticket)

    def next(self) -> int:
        self.current += 1
        return self.current


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def parse_json_output(text: str) -> dict[str, Any] | None:
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def read_epro2_log(archive_path: Path) -> tuple[str, str]:
    if not zipfile.is_zipfile(archive_path):
        raise ValueError(f"not a valid .epro2 ZIP archive: {archive_path}")
    with zipfile.ZipFile(archive_path) as archive:
        members = [
            info.filename
            for info in archive.infolist()
            if not info.is_dir()
            and info.filename.lower().endswith(".epru")
        ]
        if len(members) != 1:
            raise ValueError(
                ".epro2 must contain exactly one .epru log member"
            )
        member = members[0]
        text = archive.read(member).decode("utf-8-sig")
    return member, text


def discover_archive_schematic_choices(
    log_text: str,
) -> list[dict[str, str]]:
    documents: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line_index, raw_line in enumerate(log_text.splitlines()):
        record = parse_log_line(raw_line, line_index)
        if record is None:
            continue
        record_type = str(record.outer.get("type") or "")
        if record_type == "DOCHEAD":
            doc_inner = (
                record.inner if isinstance(record.inner, dict) else {}
            )
            current = {
                "doc_type": str(doc_inner.get("docType") or ""),
                "uuid": str(doc_inner.get("uuid") or ""),
                "meta": None,
            }
            documents.append(current)
        elif (
            record_type == "META"
            and current is not None
            and current["meta"] is None
            and isinstance(record.inner, dict)
        ):
            current["meta"] = record.inner

    schematic_titles = {
        str(document["uuid"]): str(
            (document["meta"] or {}).get("title") or ""
        )
        for document in documents
        if document["doc_type"] == "SCH"
    }
    choices: list[dict[str, str]] = []
    for document in documents:
        if document["doc_type"] != "SCH_PAGE":
            continue
        meta = document["meta"] or {}
        schematic_uuid = str(meta.get("schematic") or "")
        choices.append(
            {
                "schematicUuid": schematic_uuid,
                "schematicName": schematic_titles.get(
                    schematic_uuid, schematic_uuid
                ),
                "pageName": str(
                    meta.get("title") or document["uuid"]
                ),
                "sheetUuid": str(document["uuid"]),
            }
        )
    return choices


def resolve_epro2_layout(
    archive_path: Path,
    schematic_name: str,
    page_name: str,
) -> ProjectLayout:
    member, text = read_epro2_log(archive_path)
    choices = discover_archive_schematic_choices(text)
    if not choices:
        raise ValueError(".epro2 archive has no SCH_PAGE document")
    filtered = list(choices)
    if schematic_name:
        filtered = [
            item
            for item in filtered
            if item["schematicName"] == schematic_name
        ]
    if page_name:
        filtered = [
            item for item in filtered if item["pageName"] == page_name
        ]
    if not filtered:
        available = ", ".join(
            f"{item['schematicName']}/{item['pageName']}"
            for item in choices
        )
        raise ValueError(
            "requested schematic/page was not found in .epro2; "
            f"available: {available}"
        )
    selected = filtered[0]
    return ProjectLayout(
        kind="epro2",
        source_root=archive_path.parent,
        index_path=archive_path,
        schematic_name=selected["schematicName"],
        page_name=selected["pageName"],
        sheet_uuid=selected["sheetUuid"],
        source_relpath=Path(member),
    )


def resolve_project_layout(
    project_path: str,
    schematic_name: str = "",
    page_name: str = "",
) -> ProjectLayout:
    requested = Path(project_path).expanduser().resolve()
    if requested.is_file() and requested.suffix.lower() == ".epro2":
        return resolve_epro2_layout(
            requested, schematic_name, page_name
        )
    if requested.is_file() and requested.suffix.lower() == ".eprj3":
        source_root = requested.parent
        index_path = requested
    elif requested.is_dir():
        source_root = requested
        candidates = sorted(source_root.glob("*.eprj3"))
        if len(candidates) != 1:
            raise ValueError(
                "project directory must contain exactly one .eprj3 index"
            )
        index_path = candidates[0]
    else:
        raise ValueError(f"project path does not exist: {requested}")

    index_data = load_json(index_path)
    profile = index_data.get("profile")
    if not isinstance(profile, dict):
        raise ValueError(".eprj3 index has no profile object")
    schematics_obj = profile.get("schematics")
    sheets_obj = profile.get("sheets")
    if not isinstance(schematics_obj, dict) or not isinstance(
        sheets_obj, dict
    ):
        raise ValueError(".eprj3 index has no schematic/sheet profile")

    schematics = [
        item
        for item in schematics_obj.values()
        if isinstance(item, dict) and str(item.get("name") or "")
    ]
    if not schematics:
        raise ValueError("project has no schematics")
    if schematic_name:
        selected_schematic = next(
            (
                item
                for item in schematics
                if str(item.get("name") or "") == schematic_name
            ),
            None,
        )
        if selected_schematic is None:
            raise ValueError(
                f"schematic not found in index: {schematic_name}"
            )
    else:
        selected_schematic = schematics[0]
    selected_schematic_uuid = str(selected_schematic.get("uuid") or "")
    selected_schematic_name = str(selected_schematic.get("name") or "")

    sheets = [
        item
        for item in sheets_obj.values()
        if isinstance(item, dict)
        and str(item.get("schematic_uuid") or "")
        == selected_schematic_uuid
    ]
    if not sheets:
        raise ValueError("selected schematic has no pages")
    if page_name:
        selected_sheet = next(
            (
                item
                for item in sheets
                if str(item.get("title") or "") == page_name
            ),
            None,
        )
        if selected_sheet is None:
            raise ValueError(f"page not found in index: {page_name}")
    else:
        selected_sheet = sheets[0]

    sheet_uuid = str(selected_sheet.get("uuid") or "")
    page_title = str(selected_sheet.get("title") or "")
    if not sheet_uuid or not page_title:
        raise ValueError("selected sheet has no uuid or title")

    source_relpath = Path("sch") / selected_schematic_name / (
        page_title + ".esch2"
    )
    if not (source_root / source_relpath).is_file():
        candidates = sorted((source_root / "sch").rglob("*.esch2"))
        if len(candidates) != 1:
            raise ValueError(
                f"source file not found: {source_relpath}"
            )
        source_relpath = candidates[0].relative_to(source_root)

    return ProjectLayout(
        kind="eprj3",
        source_root=source_root,
        index_path=index_path,
        schematic_name=selected_schematic_name,
        page_name=page_title,
        sheet_uuid=sheet_uuid,
        source_relpath=source_relpath,
    )


def parse_log_line(
    line: str,
    line_index: int,
) -> ParsedRecord | None:
    stripped = line.strip()
    if not stripped or "||" not in stripped:
        return None
    left, right = stripped.split("||", 1)
    if right.endswith("|"):
        right = right[:-1]
    try:
        outer = json.loads(left)
        inner = json.loads(right)
    except json.JSONDecodeError:
        return None
    if not isinstance(outer, dict):
        return None
    if not (isinstance(inner, dict) or isinstance(inner, str) or inner is None):
        return None
    ticket = outer.get("ticket", 0)
    if not isinstance(ticket, (int, float)):
        ticket = 0
    return ParsedRecord(
        line_index=line_index,
        outer=outer,
        inner=inner,
        ticket=int(ticket),
    )


def is_ordinary_designator(value: str) -> bool:
    return bool(ORDINARY_DESIGNATOR.fullmatch(value)) and any(
        character.isdigit() for character in value
    )


def split_log_documents(log_text: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line_index, raw_line in enumerate(log_text.splitlines()):
        record = parse_log_line(raw_line, line_index)
        if record is None:
            continue
        record_type = str(record.outer.get("type") or "")
        if record_type == "DOCHEAD":
            if not isinstance(record.inner, dict):
                current = None
                continue
            current = {
                "doc_type": str(record.inner.get("docType") or ""),
                "uuid": str(record.inner.get("uuid") or ""),
                "head_inner": record.inner,
                "meta": None,
                "lines": [raw_line],
            }
            blocks.append(current)
        elif current is not None:
            current["lines"].append(raw_line)
            if (
                record_type == "META"
                and current["meta"] is None
                and isinstance(record.inner, dict)
            ):
                current["meta"] = record.inner
    return blocks


def safe_path_part(value: str, fallback: str) -> str:
    cleaned = re.sub(
        r'[\\/:*?"<>|\x00-\x1f]',
        "_",
        str(value or "").strip(),
    ).strip(" .")
    return cleaned or fallback


def unique_path_part(
    base: str,
    used: set[str],
    seed: str,
) -> str:
    candidate = base
    if candidate.casefold() not in used:
        used.add(candidate.casefold())
        return candidate
    suffix = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:6]
    candidate = f"{base}_{suffix}"
    nonce = 1
    while candidate.casefold() in used:
        candidate = f"{base}_{suffix}_{nonce}"
        nonce += 1
    used.add(candidate.casefold())
    return candidate


def convert_epro2_to_eprj3(
    archive_layout: ProjectLayout,
    destination_parent: Path,
    project_name: str,
) -> ProjectLayout:
    _, log_text = read_epro2_log(archive_layout.index_path)
    blocks = split_log_documents(log_text)
    if not blocks:
        raise RuntimeError("no DOCHEAD blocks found in .epru log")

    project_root = destination_parent / project_name
    if project_root.exists():
        raise FileExistsError(project_root)
    project_root.mkdir(parents=True)

    owner_uuid = ""
    for block in blocks:
        user = block["head_inner"].get("user")
        if isinstance(user, dict) and user.get("uuid"):
            owner_uuid = str(user["uuid"])
            break

    board_blocks = [
        block for block in blocks if block["doc_type"] == "BOARD"
    ]
    schematic_blocks = [
        block for block in blocks if block["doc_type"] == "SCH"
    ]
    page_blocks = [
        block for block in blocks if block["doc_type"] == "SCH_PAGE"
    ]
    pcb_blocks = [
        block for block in blocks if block["doc_type"] == "PCB"
    ]
    panel_blocks = [
        block for block in blocks if block["doc_type"] == "PANEL"
    ]
    config_blocks = [
        block for block in blocks if block["doc_type"] == "CONFIG"
    ]

    profile_boards: dict[str, dict[str, Any]] = {}
    for index, block in enumerate(board_blocks):
        meta = block["meta"] or {}
        board_uuid = block["uuid"] or f"board-{index + 1}"
        profile_boards[board_uuid] = {
            "uuid": board_uuid,
            "title": str(meta.get("title") or f"Board{index + 1}"),
            "zIndex": meta.get("zIndex"),
        }

    used_schematic_names: set[str] = set()
    schematic_names: dict[str, str] = {}
    profile_schematics: dict[str, dict[str, Any]] = {}
    for index, block in enumerate(schematic_blocks):
        meta = block["meta"] or {}
        schematic_uuid = block["uuid"] or f"schematic-{index + 1}"
        raw_name = str(
            meta.get("title") or f"Schematic{index + 1}"
        )
        schematic_name = unique_path_part(
            safe_path_part(raw_name, f"Schematic{index + 1}"),
            used_schematic_names,
            schematic_uuid,
        )
        schematic_names[schematic_uuid] = schematic_name
        head = block["head_inner"]
        profile_schematics[schematic_uuid] = {
            "uuid": schematic_uuid,
            "name": schematic_name,
            "board": str(meta.get("board") or ""),
            "source": "",
            "version": str(head.get("version") or ""),
            "updateTime": int(head.get("updateTime") or 0),
        }
        config_path = (
            project_root
            / "sch"
            / schematic_name
            / f"{schematic_name}.ecfg"
        )
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(
            "\n".join(block["lines"]) + "\n",
            encoding="utf-8",
        )

    profile_sheets: dict[str, dict[str, Any]] = {}
    sheet_files: dict[str, Path] = {}
    page_names_by_schematic: dict[str, set[str]] = defaultdict(set)
    for index, block in enumerate(page_blocks):
        meta = block["meta"] or {}
        sheet_uuid = block["uuid"] or f"sheet-{index + 1}"
        schematic_uuid = str(meta.get("schematic") or "")
        schematic_name = schematic_names.get(
            schematic_uuid, "Schematic"
        )
        raw_title = str(meta.get("title") or f"Sheet{index + 1}")
        page_name = unique_path_part(
            safe_path_part(raw_title, f"Sheet{index + 1}"),
            page_names_by_schematic[schematic_name],
            sheet_uuid,
        )
        head = block["head_inner"]
        profile_sheets[sheet_uuid] = {
            "uuid": sheet_uuid,
            "title": page_name,
            "schematic_uuid": schematic_uuid,
            "zIndex": meta.get("zIndex"),
            "source": "",
            "version": str(head.get("version") or ""),
            "updateTime": int(head.get("updateTime") or 0),
        }
        sheet_files[sheet_uuid] = (
            Path("sch") / schematic_name / f"{page_name}.esch2"
        )

    used_pcb_names: set[str] = set()
    profile_pcbs: dict[str, dict[str, Any]] = {}
    for index, block in enumerate(pcb_blocks):
        meta = block["meta"] or {}
        pcb_uuid = block["uuid"] or f"pcb-{index + 1}"
        pcb_name = unique_path_part(
            safe_path_part(
                str(meta.get("title") or f"PCB{index + 1}"),
                f"PCB{index + 1}",
            ),
            used_pcb_names,
            pcb_uuid,
        )
        head = block["head_inner"]
        profile_pcbs[pcb_uuid] = {
            "uuid": pcb_uuid,
            "title": pcb_name,
            "board": str(meta.get("board") or ""),
            "parent_uuid": str(meta.get("parent") or ""),
            "source": "",
            "version": str(head.get("version") or ""),
            "updateTime": int(head.get("updateTime") or 0),
        }

    used_panel_names: set[str] = set()
    profile_panels: dict[str, dict[str, Any]] = {}
    for index, block in enumerate(panel_blocks):
        meta = block["meta"] or {}
        panel_uuid = block["uuid"] or f"panel-{index + 1}"
        panel_name = unique_path_part(
            safe_path_part(
                str(meta.get("title") or f"Panel{index + 1}"),
                f"Panel{index + 1}",
            ),
            used_panel_names,
            panel_uuid,
        )
        profile_panels[panel_uuid] = {
            "uuid": panel_uuid,
            "title": panel_name,
            "zIndex": meta.get("zIndex"),
        }
        panel_path = project_root / "panel" / f"{panel_name}.epan2"
        panel_path.parent.mkdir(parents=True, exist_ok=True)
        panel_path.write_text(
            "\n".join(block["lines"]) + "\n",
            encoding="utf-8",
        )

    library_lines_by_type: dict[str, list[str]] = {
        "SYMBOL": [],
        "FOOTPRINT": [],
        "DEVICE": [],
        "BLOB": [],
    }
    for block in blocks:
        doc_type = block["doc_type"]
        if doc_type in library_lines_by_type:
            library_lines_by_type[doc_type].extend(block["lines"])
    all_library_lines = (
        library_lines_by_type["SYMBOL"]
        + library_lines_by_type["FOOTPRINT"]
        + library_lines_by_type["DEVICE"]
        + library_lines_by_type["BLOB"]
    )
    pcb_library_lines = (
        library_lines_by_type["FOOTPRINT"]
        + library_lines_by_type["BLOB"]
    )

    for block in page_blocks:
        sheet_uuid = block["uuid"]
        relative = sheet_files.get(sheet_uuid)
        if relative is None:
            continue
        target = project_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            "\n".join(all_library_lines + block["lines"]) + "\n",
            encoding="utf-8",
        )

    for block in pcb_blocks:
        pcb_uuid = block["uuid"]
        entry = profile_pcbs.get(pcb_uuid)
        if entry is None:
            continue
        target = (
            project_root / "pcb" / f"{entry['title']}.epcb2"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            "\n".join(pcb_library_lines + block["lines"]) + "\n",
            encoding="utf-8",
        )

    config_meta: dict[str, Any] = {}
    if config_blocks and isinstance(
        config_blocks[0]["meta"], dict
    ):
        config_meta = config_blocks[0]["meta"]
    default_sheet = str(config_meta.get("defaultSheet") or "")
    if not default_sheet:
        for block in blocks:
            if block["doc_type"] != "DEVICE":
                continue
            meta = block["meta"] or {}
            title = str(meta.get("title") or "")
            if title.startswith("Drawing-Symbol"):
                default_sheet = block["uuid"]
                break

    index_document = {
        "name": project_name,
        "owner_uuid": owner_uuid,
        "creator_uuid": owner_uuid,
        "created_at": "",
        "updated_at": "",
        "modifier_uuid": owner_uuid,
        "content": "",
        "archive": False,
        "cbb_project": 0,
        "thumb": "",
        "ticket": 1,
        "g_ticket": 1,
        "boards": [],
        "block_symbol_attrs_groups": {},
        "default_sheet": default_sheet,
        "branch_uuid": "",
        "pcb_count": 0,
        "format": "folder",
        "profile": {
            "boards": profile_boards,
            "schematics": profile_schematics,
            "sheets": profile_sheets,
            "pcbs": profile_pcbs,
            "panels": profile_panels,
            "blockSymbols": {},
            "owner": {"uuid": owner_uuid},
            "simSchematics": {},
            "simulations": {},
        },
        "config": {
            "defaultSheet": default_sheet,
            "settings": {},
        },
    }
    index_path = project_root / f"{project_name}.eprj3"
    write_json(index_path, index_document)

    selected_sheet_uuid = archive_layout.sheet_uuid
    if selected_sheet_uuid not in profile_sheets:
        if not profile_sheets:
            raise RuntimeError(
                "converted project has no schematic pages"
            )
        selected_sheet_uuid = next(iter(profile_sheets))
    selected_sheet = profile_sheets[selected_sheet_uuid]
    selected_schematic_uuid = str(
        selected_sheet.get("schematic_uuid") or ""
    )
    selected_schematic_name = schematic_names.get(
        selected_schematic_uuid,
        archive_layout.schematic_name,
    )
    return ProjectLayout(
        kind="eprj3",
        source_root=project_root,
        index_path=index_path,
        schematic_name=selected_schematic_name,
        page_name=str(
            selected_sheet.get("title") or archive_layout.page_name
        ),
        sheet_uuid=selected_sheet_uuid,
        source_relpath=sheet_files[selected_sheet_uuid],
    )


def component_display_name(
    inner: dict[str, Any],
    attrs: list[EffectiveRecord],
) -> str:
    attrs_obj = inner.get("attrs")
    if isinstance(attrs_obj, dict):
        raw = attrs_obj.get("DeviceName")
        if isinstance(raw, dict):
            name = str(raw.get("name") or "")
            if name:
                return name
        elif isinstance(raw, str) and raw:
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict) and parsed.get("name"):
                return str(parsed["name"])
    for attr in attrs:
        if attr.inner.get("key") == "Name":
            value = attr.inner.get("value")
            if isinstance(value, str) and value:
                return value
    return ""


def analyze_document(
    source_path: Path,
    preferred_uuid: str,
    text: str | None = None,
) -> DocumentView:
    if text is None:
        text = source_path.read_text(encoding="utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    raw_lines = text.splitlines()
    documents: list[dict[str, Any]] = []
    current_document: dict[str, Any] | None = None
    max_ticket = 0

    for line_index, raw_line in enumerate(raw_lines):
        record = parse_log_line(raw_line, line_index)
        if record is None:
            continue
        max_ticket = max(max_ticket, record.ticket)
        record_type = str(record.outer.get("type") or "")
        if record_type == "DOCHEAD":
            if current_document is not None:
                current_document["end"] = line_index
            doc_inner = (
                record.inner if isinstance(record.inner, dict) else {}
            )
            current_document = {
                "start": line_index,
                "end": len(raw_lines),
                "doc_type": str(doc_inner.get("docType") or ""),
                "uuid": str(doc_inner.get("uuid") or ""),
                "records": [],
            }
            documents.append(current_document)
            continue
        if current_document is not None:
            current_document["records"].append(record)

    schematic_documents = [
        item for item in documents if item["doc_type"] == "SCH_PAGE"
    ]
    if not schematic_documents:
        raise ValueError("no SCH_PAGE document found in source file")
    selected = next(
        (
            item
            for item in schematic_documents
            if item["uuid"] == preferred_uuid
        ),
        schematic_documents[-1],
    )

    operations: dict[tuple[str, str], ParsedRecord] = {}
    for record in selected["records"]:
        record_type = str(record.outer.get("type") or "")
        record_id = str(record.outer.get("id") or "")
        if not record_type or not record_id:
            continue
        key = (record_type, record_id)
        existing = operations.get(key)
        if existing is None or record.ticket >= existing.ticket:
            operations[key] = record

    effective: dict[tuple[str, str], EffectiveRecord] = {}
    for key, record in operations.items():
        if not isinstance(record.inner, dict):
            continue
        effective[key] = EffectiveRecord(
            outer=record.outer,
            inner=record.inner,
            ticket=record.ticket,
            line_index=record.line_index,
        )

    attrs_by_parent: dict[str, list[EffectiveRecord]] = defaultdict(list)
    for (record_type, _), record in effective.items():
        if record_type != "ATTR":
            continue
        parent_id = str(record.inner.get("parentId") or "")
        if parent_id:
            attrs_by_parent[parent_id].append(record)

    components: list[ComponentInfo] = []
    for (record_type, component_id), record in effective.items():
        if record_type != "COMPONENT":
            continue
        attrs = attrs_by_parent.get(component_id, [])
        designator_records = [
            attr
            for attr in attrs
            if attr.inner.get("key") == "Designator"
            and isinstance(attr.inner.get("value"), str)
            and str(attr.inner.get("value") or "")
        ]
        if not designator_records:
            continue
        designator_record = max(
            designator_records, key=lambda item: item.ticket
        )
        designator = str(designator_record.inner.get("value") or "")
        component_name = component_display_name(record.inner, attrs)
        if component_name.startswith(
            ("Power-", "Ground-", "Drawing-")
        ):
            continue
        if not is_ordinary_designator(designator):
            continue
        components.append(
            ComponentInfo(
                component=record,
                designator_record=designator_record,
                designator=designator,
                component_name=component_name,
            )
        )
    components.sort(key=lambda item: item.designator)

    line_records = [
        record
        for (record_type, _), record in effective.items()
        if record_type == "LINE"
    ]
    wire_records = {
        record_id: record
        for (record_type, record_id), record in effective.items()
        if record_type == "WIRE"
    }

    return DocumentView(
        path=source_path,
        raw_lines=raw_lines,
        newline=newline,
        doc_type=selected["doc_type"],
        doc_uuid=selected["uuid"],
        insert_line=int(selected["end"]),
        max_ticket=max_ticket,
        effective=effective,
        components=components,
        line_records=line_records,
        wire_records=wire_records,
        attrs_by_parent=dict(attrs_by_parent),
    )


def format_record(outer: dict[str, Any], inner: Any) -> str:
    outer_text = json.dumps(
        outer, ensure_ascii=False, separators=(",", ":")
    )
    if inner is None or inner == "":
        inner_text = '""'
    else:
        inner_text = json.dumps(
            inner, ensure_ascii=False, separators=(",", ":")
        )
    return f"{outer_text}||{inner_text}|"


def append_update_line(
    record: EffectiveRecord,
    updated_inner: dict[str, Any],
    tickets: TicketAllocator,
) -> str:
    outer = copy.deepcopy(record.outer)
    outer["ticket"] = tickets.next()
    return format_record(outer, updated_inner)


def append_delete_line(
    record: EffectiveRecord,
    tickets: TicketAllocator,
) -> str:
    outer = copy.deepcopy(record.outer)
    outer["ticket"] = tickets.next()
    return format_record(outer, "")


def append_new_line(
    record_type: str,
    record_id: str,
    inner: dict[str, Any],
    tickets: TicketAllocator,
) -> str:
    outer = {
        "type": record_type,
        "ticket": tickets.next(),
        "id": record_id,
    }
    return format_record(outer, inner)


def stable_identifier(seed: str, used_ids: set[str]) -> str:
    nonce = 0
    while True:
        material = f"{seed}|{nonce}".encode("utf-8")
        identifier = hashlib.sha256(material).hexdigest()[:16]
        if identifier not in used_ids:
            used_ids.add(identifier)
            return identifier
        nonce += 1


def skipped_plan(
    mutation_id: str,
    description: str,
    expected_codes: list[str],
    reason: str,
) -> MutationPlan:
    return MutationPlan(
        mutation_id=mutation_id,
        description=description,
        expected_codes=expected_codes,
        skipped_reason=reason,
    )


def plan_duplicate_designator(view: DocumentView) -> MutationPlan:
    mutation_id = "duplicate_designator"
    description = (
        "Rename one placed component to another component's designator."
    )
    expected = ["DUPLICATE_DESIGNATOR", "REPEATREFDES"]
    if len(view.components) < 2:
        return skipped_plan(
            mutation_id,
            description,
            expected,
            "fewer than two ordinary components are available",
        )
    target = view.components[0]
    source = next(
        (
            item
            for item in view.components[1:]
            if item.designator != target.designator
        ),
        None,
    )
    if source is None:
        return skipped_plan(
            mutation_id,
            description,
            expected,
            "no second distinct designator is available",
        )
    tickets = TicketAllocator(view.max_ticket)
    updated = copy.deepcopy(target.designator_record.inner)
    updated["value"] = source.designator
    line = append_update_line(target.designator_record, updated, tickets)
    return MutationPlan(
        mutation_id=mutation_id,
        description=(
            f"Change {target.designator} to {source.designator}, "
            "creating a duplicate designator."
        ),
        expected_codes=expected,
        lines=[line],
        expected_designator=source.designator,
        expected_primitive_ids=[
            str(target.component.outer.get("id") or ""),
            str(source.component.outer.get("id") or ""),
        ],
        metadata={
            "targetComponentId": target.component.outer.get("id"),
            "targetDesignator": target.designator,
            "sourceComponentId": source.component.outer.get("id"),
            "sourceDesignator": source.designator,
            "mutatedDesignator": source.designator,
            "attributeRecordId": target.designator_record.outer.get("id"),
        },
    )


def plan_unassigned_designator(view: DocumentView) -> MutationPlan:
    mutation_id = "unassigned_designator"
    description = "Clear one placed component's designator."
    expected = ["UNASSIGNED_DESIGNATOR", "AUTOREFDES"]
    if not view.components:
        return skipped_plan(
            mutation_id,
            description,
            expected,
            "no ordinary component is available",
        )
    target = view.components[-1]
    tickets = TicketAllocator(view.max_ticket)
    updated = copy.deepcopy(target.designator_record.inner)
    updated["value"] = ""
    line = append_update_line(target.designator_record, updated, tickets)
    return MutationPlan(
        mutation_id=mutation_id,
        description=f"Clear designator {target.designator}.",
        expected_codes=expected,
        lines=[line],
        expected_primitive_ids=[
            str(target.component.outer.get("id") or "")
        ],
        metadata={
            "targetComponentId": target.component.outer.get("id"),
            "targetDesignator": target.designator,
            "mutatedDesignator": "",
            "attributeRecordId": target.designator_record.outer.get("id"),
        },
    )


def endpoint_distance(
    inner: dict[str, Any],
    x: float,
    y: float,
) -> float:
    start_x = inner.get("startX")
    start_y = inner.get("startY")
    end_x = inner.get("endX")
    end_y = inner.get("endY")
    if not all(
        isinstance(value, (int, float))
        for value in (start_x, start_y, end_x, end_y)
    ):
        return math.inf
    return min(
        math.hypot(float(start_x) - x, float(start_y) - y),
        math.hypot(float(end_x) - x, float(end_y) - y),
    )


def baseline_unconnected_pins(
    baseline_detect: dict[str, Any] | None,
) -> set[tuple[str, str]]:
    result: set[tuple[str, str]] = set()
    if not isinstance(baseline_detect, dict):
        return result
    issues = baseline_detect.get("issues")
    if not isinstance(issues, list):
        return result
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        if issue.get("code") != "PIN_NO_NET_NO_NC":
            continue
        evidence = issue.get("evidence")
        if not isinstance(evidence, dict):
            evidence = {}
        designator = str(
            issue.get("designator")
            or evidence.get("designator")
            or ""
        )
        pin_number = str(
            evidence.get("pinNumber")
            or evidence.get("pin_number")
            or ""
        )
        if designator and pin_number:
            result.add((designator, pin_number))
    return result


def connected_pin_candidates(
    view: DocumentView,
    baseline_detect: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not isinstance(baseline_detect, dict):
        return []
    y_sign = coordinate_y_sign(view, baseline_detect)
    already_unconnected = baseline_unconnected_pins(baseline_detect)
    components = baseline_detect.get("components")
    if not isinstance(components, list):
        components = []

    candidates: list[dict[str, Any]] = []
    for component in components:
        if not isinstance(component, dict):
            continue
        designator = str(component.get("designator") or "")
        component_name = str(component.get("componentName") or "")
        if not is_ordinary_designator(designator):
            continue
        if component_name.startswith(
            ("Power-", "Ground-", "Drawing-")
        ):
            continue
        pins = component.get("pins")
        if not isinstance(pins, list):
            continue
        for pin in pins:
            if not isinstance(pin, dict):
                continue
            pin_number = str(pin.get("pinNumber") or "")
            x = pin.get("x")
            y = pin.get("y")
            if (
                not pin_number
                or pin.get("noConnected") is True
                or not isinstance(x, (int, float))
                or not isinstance(y, (int, float))
                or (designator, pin_number) in already_unconnected
            ):
                continue
            touching = [
                record
                for record in view.line_records
                if str(record.inner.get("lineGroup") or "")
                in view.wire_records
                and endpoint_distance(
                    record.inner,
                    float(x),
                    float(y) * y_sign,
                )
                <= 0.6
            ]
            if not touching:
                continue
            candidates.append(
                {
                    "designator": designator,
                    "pinNumber": pin_number,
                    "pinId": str(pin.get("pinId") or ""),
                    "x": x,
                    "y": y,
                    "touching": touching,
                }
            )
    candidates.sort(
        key=lambda item: (
            item["designator"],
            _pin_sort_key(item["pinNumber"]),
        )
    )
    return candidates


def plan_disconnect_connected_pin(
    view: DocumentView,
    baseline_detect: dict[str, Any] | None,
) -> MutationPlan:
    mutation_id = "disconnect_connected_pin"
    description = (
        "Delete the schematic wire segment(s) touching a connected pin."
    )
    expected = [
        "PIN_NO_NET_NO_NC",
        "FLOATING_PIN",
        "CHECKFLOATPIN",
    ]
    if not isinstance(baseline_detect, dict):
        return skipped_plan(
            mutation_id,
            description,
            expected,
            "baseline detection is required to locate connected pins",
        )
    candidates = connected_pin_candidates(view, baseline_detect)

    if not candidates:
        return skipped_plan(
            mutation_id,
            description,
            expected,
            "no connected non-power pin with a touching wire was found",
        )
    selected = candidates[0]
    touching_records: list[EffectiveRecord] = selected["touching"]
    touching_ids = {
        str(record.outer.get("id") or "")
        for record in touching_records
    }
    wire_groups = {
        str(record.inner.get("lineGroup") or "")
        for record in touching_records
    }
    records_to_delete: list[EffectiveRecord] = list(touching_records)
    removed_wire_groups: list[str] = []
    for wire_group in sorted(wire_groups):
        remaining = [
            record.outer.get("id")
            for record in view.line_records
            if record.inner.get("lineGroup") == wire_group
            and str(record.outer.get("id") or "") not in touching_ids
        ]
        if remaining:
            continue
        wire_record = view.wire_records.get(wire_group)
        if wire_record is not None:
            records_to_delete.append(wire_record)
        records_to_delete.extend(
            view.attrs_by_parent.get(wire_group, [])
        )
        removed_wire_groups.append(wire_group)

    deduplicated: dict[tuple[str, str], EffectiveRecord] = {}
    for record in records_to_delete:
        key = (
            str(record.outer.get("type") or ""),
            str(record.outer.get("id") or ""),
        )
        deduplicated[key] = record
    ordered = sorted(deduplicated.values(), key=lambda item: (
        str(item.outer.get("type") or ""),
        str(item.outer.get("id") or ""),
    ))
    tickets = TicketAllocator(view.max_ticket)
    lines = [append_delete_line(record, tickets) for record in ordered]
    return MutationPlan(
        mutation_id=mutation_id,
        description=(
            f"Disconnect {selected['designator']}.{selected['pinNumber']} "
            f"by deleting {len(touching_ids)} touching wire segment(s)."
        ),
        expected_codes=expected,
        lines=lines,
        expected_designator=selected["designator"],
        expected_pin_number=selected["pinNumber"],
        expected_primitive_ids=[
            value
            for value in [selected["pinId"]]
            if value
        ],
        metadata={
            "designator": selected["designator"],
            "pinNumber": selected["pinNumber"],
            "pinId": selected["pinId"],
            "x": selected["x"],
            "y": selected["y"],
            "deletedLineIds": sorted(touching_ids),
            "removedWireGroups": removed_wire_groups,
            "deletedRecordCount": len(ordered),
        },
    )


def _pin_sort_key(value: str) -> tuple[int, str]:
    try:
        return (int(value), value)
    except ValueError:
        return (10**9, value)


def point_segment_distance(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> float:
    dx = bx - ax
    dy = by - ay
    length_sq = dx * dx + dy * dy
    if length_sq <= 0:
        return math.hypot(px - ax, py - ay)
    ratio = ((px - ax) * dx + (py - ay) * dy) / length_sq
    ratio = max(0.0, min(1.0, ratio))
    closest_x = ax + ratio * dx
    closest_y = ay + ratio * dy
    return math.hypot(px - closest_x, py - closest_y)


def wire_geometry(
    view: DocumentView,
) -> tuple[
    list[tuple[float, float]],
    list[tuple[float, float, float, float]],
]:
    points: list[tuple[float, float]] = []
    segments: list[tuple[float, float, float, float]] = []
    for (record_type, _), record in view.effective.items():
        if record_type == "COMPONENT":
            x = record.inner.get("x")
            y = record.inner.get("y")
            if isinstance(x, (int, float)) and isinstance(
                y, (int, float)
            ):
                points.append((float(x), float(y)))
        elif record_type == "LINE":
            coords = [
                record.inner.get(key)
                for key in ("startX", "startY", "endX", "endY")
            ]
            if all(isinstance(value, (int, float)) for value in coords):
                ax, ay, bx, by = (float(value) for value in coords)
                points.extend([(ax, ay), (bx, by)])
                segments.append((ax, ay, bx, by))
    return points, segments


def coordinate_y_sign(
    view: DocumentView,
    baseline_detect: dict[str, Any] | None,
) -> int:
    endpoints = {
        (
            round(float(record.inner[key_x]), 3),
            round(float(record.inner[key_y]), 3),
        )
        for record in view.line_records
        for key_x, key_y in (
            ("startX", "startY"),
            ("endX", "endY"),
        )
        if isinstance(record.inner.get(key_x), (int, float))
        and isinstance(record.inner.get(key_y), (int, float))
    }
    same = 0
    opposite = 0
    if endpoints and isinstance(baseline_detect, dict):
        components = baseline_detect.get("components")
        if isinstance(components, list):
            for component in components:
                if not isinstance(component, dict):
                    continue
                pins = component.get("pins")
                if not isinstance(pins, list):
                    continue
                for pin in pins:
                    if not isinstance(pin, dict):
                        continue
                    x = pin.get("x")
                    y = pin.get("y")
                    if not isinstance(x, (int, float)) or not isinstance(
                        y, (int, float)
                    ):
                        continue
                    point = (round(float(x), 3), round(float(y), 3))
                    if point in endpoints:
                        same += 1
                    if (point[0], -point[1]) in endpoints:
                        opposite += 1
    if opposite > same:
        return -1
    if same > opposite:
        return 1
    directions = {
        str(record.inner.get("yAxisDirection") or "")
        for record in view.line_records
        if str(record.inner.get("yAxisDirection") or "")
    }
    if "down" in directions and "up" not in directions:
        return -1
    if "up" in directions:
        return 1
    return -1 if view.line_records else 1


def choose_free_wire_origin(view: DocumentView) -> tuple[int, int]:
    points, segments = wire_geometry(view)
    if not points:
        return (100, 100)
    min_x = min(point[0] for point in points)
    max_x = max(point[0] for point in points)
    min_y = min(point[1] for point in points)
    max_y = max(point[1] for point in points)
    if max_x - min_x < 40:
        min_x -= 50
        max_x += 50
    if max_y - min_y < 40:
        min_y -= 50
        max_y += 50
    span_x = max_x - min_x
    span_y = max_y - min_y
    search_min_x = min_x + span_x * 0.05
    search_max_x = max_x - span_x * 0.05
    search_min_y = min_y + span_y * 0.05
    search_max_y = max_y - span_y * 0.05
    step = max(
        10,
        int(min(span_x, span_y) / 40 // 10 * 10),
    )
    start_x = math.ceil(search_min_x / 10) * 10
    start_y = math.ceil(search_min_y / 10) * 10
    stop_x = math.floor(search_max_x / 10) * 10
    stop_y = math.floor(search_max_y / 10) * 10
    if start_x > stop_x or start_y > stop_y:
        start_x = math.ceil(min_x / 10) * 10
        start_y = math.ceil(min_y / 10) * 10
        stop_x = math.floor(max_x / 10) * 10
        stop_y = math.floor(max_y / 10) * 10

    best: tuple[float, int, int] | None = None
    for x in range(start_x, stop_x + 1, step):
        for y in range(start_y, stop_y + 1, step):
            distance = min(
                [math.hypot(x - px, y - py) for px, py in points]
                + [
                    point_segment_distance(x, y, ax, ay, bx, by)
                    for ax, ay, bx, by in segments
                ]
            )
            candidate = (distance, x, y)
            if best is None or candidate > best:
                best = candidate
    if best is None:
        center_x = int(round(((min_x + max_x) / 2) / 10) * 10)
        center_y = int(round(((min_y + max_y) / 2) / 10) * 10)
        return (center_x, center_y)
    return (best[1], best[2])


def choose_open_wire_direction(
    view: DocumentView,
    x: float,
    y: float,
) -> tuple[int, int] | None:
    points, segments = wire_geometry(view)
    best: tuple[float, tuple[int, int]] | None = None
    for dx, dy in ((-30, 0), (30, 0), (0, 30), (0, -30)):
        clearances: list[float] = []
        for sample_x, sample_y in (
            (x + dx / 2, y + dy / 2),
            (x + dx, y + dy),
        ):
            clearances.extend(
                math.hypot(sample_x - px, sample_y - py)
                for px, py in points
                if math.hypot(px - x, py - y) > 0.6
            )
            clearances.extend(
                point_segment_distance(
                    sample_x, sample_y, ax, ay, bx, by
                )
                for ax, ay, bx, by in segments
            )
        clearance = min(clearances) if clearances else math.inf
        candidate = (clearance, (dx, dy))
        if best is None or candidate > best:
            best = candidate
    if best is None or best[0] <= 1.0:
        return None
    return best[1]


def plan_inject_dangling_wire(
    view: DocumentView,
    baseline_detect: dict[str, Any] | None,
) -> MutationPlan:
    mutation_id = "inject_dangling_wire"
    description = (
        "Replace a pin connection with one named open-ended wire."
    )
    expected = ["DANGLING_WIRE", "SHOWDANDLING"]
    if not isinstance(baseline_detect, dict):
        return skipped_plan(
            mutation_id,
            description,
            expected,
            "baseline detection is required to locate component pins",
        )
    y_sign = coordinate_y_sign(view, baseline_detect)
    candidates = connected_pin_candidates(view, baseline_detect)
    selected: dict[str, Any] | None = None
    direction: tuple[int, int] | None = None
    for candidate in candidates:
        direction = choose_open_wire_direction(
            view,
            float(candidate["x"]),
            float(candidate["y"]) * y_sign,
        )
        if direction is not None:
            selected = candidate
            break
    disconnected = selected is not None

    if selected is None:
        design = baseline_detect.get("design")
        net_members = (
            design.get("netMembers")
            if isinstance(design, dict)
            else None
        )
        net_by_pin: set[tuple[str, str]] = set()
        if isinstance(net_members, dict):
            for members in net_members.values():
                if not isinstance(members, list):
                    continue
                for member in members:
                    if isinstance(member, dict):
                        designator = str(
                            member.get("designator") or ""
                        )
                        pin_number = str(
                            member.get("pinNumber") or ""
                        )
                        if designator and pin_number:
                            net_by_pin.add(
                                (designator, pin_number)
                            )
        unconnected: list[dict[str, Any]] = []
        components = baseline_detect.get("components")
        if isinstance(components, list):
            for component in components:
                if not isinstance(component, dict):
                    continue
                designator = str(
                    component.get("designator") or ""
                )
                component_name = str(
                    component.get("componentName") or ""
                )
                if not is_ordinary_designator(designator):
                    continue
                if component_name.startswith(
                    ("Power-", "Ground-", "Drawing-")
                ):
                    continue
                pins = component.get("pins")
                if not isinstance(pins, list):
                    continue
                for pin in pins:
                    if not isinstance(pin, dict):
                        continue
                    pin_number = str(
                        pin.get("pinNumber") or ""
                    )
                    x = pin.get("x")
                    y = pin.get("y")
                    if (
                        not pin_number
                        or pin.get("noConnected") is True
                        or not isinstance(x, (int, float))
                        or not isinstance(y, (int, float))
                        or (designator, pin_number) in net_by_pin
                    ):
                        continue
                    unconnected.append(
                        {
                            "designator": designator,
                            "pinNumber": pin_number,
                            "pinId": str(
                                pin.get("pinId") or ""
                            ),
                            "x": x,
                            "y": y,
                            "touching": [],
                        }
                    )
        unconnected.sort(
            key=lambda item: (
                item["designator"],
                _pin_sort_key(item["pinNumber"]),
            )
        )
        for candidate in unconnected:
            direction = choose_open_wire_direction(
                view,
                float(candidate["x"]),
                float(candidate["y"]) * y_sign,
            )
            if direction is not None:
                selected = candidate
                break

    if selected is None or direction is None:
        return skipped_plan(
            mutation_id,
            description,
            expected,
            "no ordinary pin has room for an open-ended wire",
        )

    x = int(selected["x"])
    y = int(selected["y"] * y_sign)
    dx, dy = direction
    used_ids = {
        str(record.outer.get("id") or "")
        for record in view.effective.values()
    }
    seed_prefix = (
        f"{view.path.name}|{view.doc_uuid}|dangling|"
        f"{selected['designator']}|{selected['pinNumber']}|{x}|{y}"
    )
    wire_id = stable_identifier(seed_prefix + "|wire", used_ids)
    line_id = stable_identifier(seed_prefix + "|line", used_ids)
    net_attr_id = stable_identifier(
        seed_prefix + "|net_attr", used_ids
    )
    max_z = 0
    for record in view.wire_records.values():
        value = record.inner.get("zIndex")
        if isinstance(value, (int, float)):
            max_z = max(max_z, int(value))
    tickets = TicketAllocator(view.max_ticket)
    records: list[str] = []
    deleted_line_ids: list[str] = []
    removed_wire_groups: list[str] = []
    if disconnected:
        touching: list[EffectiveRecord] = selected["touching"]
        touching_ids = {
            str(record.outer.get("id") or "")
            for record in touching
        }
        deleted_line_ids = sorted(touching_ids)
        wire_groups = {
            str(record.inner.get("lineGroup") or "")
            for record in touching
        }
        to_delete: dict[tuple[str, str], EffectiveRecord] = {}
        for record in touching:
            key = (
                str(record.outer.get("type") or ""),
                str(record.outer.get("id") or ""),
            )
            to_delete[key] = record
        for wire_group in sorted(wire_groups):
            remaining = [
                record
                for record in view.line_records
                if record.inner.get("lineGroup") == wire_group
                and str(record.outer.get("id") or "")
                not in touching_ids
            ]
            if remaining:
                continue
            wire_record = view.wire_records.get(wire_group)
            if wire_record is not None:
                to_delete[
                    (
                        str(wire_record.outer.get("type") or ""),
                        str(wire_record.outer.get("id") or ""),
                    )
                ] = wire_record
            for attr in view.attrs_by_parent.get(wire_group, []):
                to_delete[
                    (
                        str(attr.outer.get("type") or ""),
                        str(attr.outer.get("id") or ""),
                    )
                ] = attr
            removed_wire_groups.append(wire_group)
        for record in sorted(
            to_delete.values(),
            key=lambda item: (
                str(item.outer.get("type") or ""),
                str(item.outer.get("id") or ""),
            ),
        ):
            records.append(append_delete_line(record, tickets))

    wire_line = append_new_line(
        "WIRE",
        wire_id,
        {
            "groupId": "",
            "locked": False,
            "zIndex": max_z + 1,
        },
        tickets,
    )
    line_inner = {
        "lineGroup": wire_id,
        "startX": x,
        "startY": y,
        "endX": x + dx,
        "endY": y + dy,
        "strokeColor": None,
        "strokeStyle": None,
        "fillColor": "none",
        "strokeWidth": None,
        "fillStyle": None,
    }
    existing_nets = {
        str(attr.inner.get("value") or "")
        for attrs in view.attrs_by_parent.values()
        for attr in attrs
        if attr.inner.get("key") == "NET"
        and str(attr.inner.get("value") or "")
    }
    net_name = f"MUT_DANGLING_{wire_id[:6].upper()}"
    nonce = 1
    while net_name in existing_nets:
        net_name = (
            f"MUT_DANGLING_{wire_id[:6].upper()}_{nonce}"
        )
        nonce += 1
    net_attr_inner = {
        "groupId": "",
        "locked": False,
        "zIndex": max_z + 2,
        "parentId": wire_id,
        "key": "NET",
        "value": net_name,
        "keyVisible": False,
        "valueVisible": True,
        "x": x,
        "y": y,
        "rotation": 0,
        "color": None,
        "fillColor": None,
        "fontFamily": None,
        "fontSize": None,
        "strikeout": None,
        "underline": None,
        "italic": None,
        "fontWeight": None,
        "align": None,
        "version": "2.0",
    }
    records.extend([
        wire_line,
        append_new_line("LINE", line_id, line_inner, tickets),
        append_new_line(
            "ATTR", net_attr_id, net_attr_inner, tickets
        ),
    ])
    return MutationPlan(
        mutation_id=mutation_id,
        description=(
            f"Replace {selected['designator']}."
            f"{selected['pinNumber']} with single open wire {net_name}."
        ),
        expected_codes=expected,
        lines=records,
        expected_primitive_ids=[wire_id, line_id, net_attr_id],
        metadata={
            "designator": selected["designator"],
            "pinNumber": selected["pinNumber"],
            "pinId": selected["pinId"],
            "wireId": wire_id,
            "lineIds": [line_id],
            "netAttrId": net_attr_id,
            "netName": net_name,
            "disconnectedExistingConnection": disconnected,
            "deletedLineIds": deleted_line_ids,
            "removedWireGroups": removed_wire_groups,
            "origin": {"x": x, "y": y},
            "end": {"x": x + dx, "y": y + dy},
            "sourceYAxisSign": y_sign,
        },
    )


def plan_inject_floating_wire(view: DocumentView) -> MutationPlan:
    mutation_id = "inject_floating_wire"
    description = (
        "Append an isolated two-segment wire in a free area with open ends."
    )
    expected = ["SHOWFLOATING"]
    x, y = choose_free_wire_origin(view)
    used_ids = {
        str(record.outer.get("id") or "")
        for record in view.effective.values()
    }
    seed_prefix = f"{view.path.name}|{view.doc_uuid}|floating|{x}|{y}"
    wire_id = stable_identifier(seed_prefix + "|wire", used_ids)
    line_1_id = stable_identifier(seed_prefix + "|line1", used_ids)
    line_2_id = stable_identifier(seed_prefix + "|line2", used_ids)
    max_z = 0
    for record in view.wire_records.values():
        value = record.inner.get("zIndex")
        if isinstance(value, (int, float)):
            max_z = max(max_z, int(value))
    tickets = TicketAllocator(view.max_ticket)
    wire_line = append_new_line(
        "WIRE", wire_id, {"zIndex": max_z + 1}, tickets
    )
    line_1 = {
        "fillColor": None,
        "fillStyle": None,
        "strokeColor": None,
        "strokeStyle": None,
        "strokeWidth": None,
        "startX": x,
        "startY": y,
        "endX": x + 30,
        "endY": y,
        "lineGroup": wire_id,
        "yAxisDirection": "up",
    }
    line_2 = {
        "fillColor": None,
        "fillStyle": None,
        "strokeColor": None,
        "strokeStyle": None,
        "strokeWidth": None,
        "startX": x + 30,
        "startY": y,
        "endX": x + 30,
        "endY": y + 30,
        "lineGroup": wire_id,
        "yAxisDirection": "up",
    }
    records = [
        wire_line,
        append_new_line("LINE", line_1_id, line_1, tickets),
        append_new_line("LINE", line_2_id, line_2, tickets),
    ]
    return MutationPlan(
        mutation_id=mutation_id,
        description=(
            f"Append floating wire at ({x}, {y}) with "
            f"two segments of length 30."
        ),
        expected_codes=expected,
        lines=records,
        expected_primitive_ids=[wire_id, line_1_id, line_2_id],
        metadata={
            "wireId": wire_id,
            "lineIds": [line_1_id, line_2_id],
            "origin": {"x": x, "y": y},
            "endpoints": [
                {"x": x, "y": y},
                {"x": x + 30, "y": y},
                {"x": x + 30, "y": y + 30},
            ],
            "nativeDrcRuleObserved": "SHOWFLOATING",
        },
    )


def build_all_mutation_plans(
    view: DocumentView,
    baseline_detect: dict[str, Any] | None,
    selected: set[str],
) -> list[MutationPlan]:
    builders = {
        "duplicate_designator": lambda: plan_duplicate_designator(view),
        "unassigned_designator": lambda: plan_unassigned_designator(view),
        "disconnect_connected_pin": lambda: plan_disconnect_connected_pin(
            view, baseline_detect
        ),
        "inject_dangling_wire": lambda: plan_inject_dangling_wire(
            view, baseline_detect
        ),
        "inject_floating_wire": lambda: plan_inject_floating_wire(view),
    }
    if not selected:
        selected = set(MUTATION_IDS)
    return [
        builders[mutation_id]()
        for mutation_id in MUTATION_IDS
        if mutation_id in selected
    ]


def file_manifest(root: Path) -> dict[str, dict[str, Any]]:
    manifest: dict[str, dict[str, Any]] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        data = path.read_bytes()
        manifest[relative] = {
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    return manifest


def source_snapshot(layout: ProjectLayout) -> dict[str, Any]:
    if layout.kind == "epro2":
        data = layout.index_path.read_bytes()
        return {
            "kind": "epro2-archive",
            "path": str(layout.index_path),
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    return {
        "kind": "eprj3-folder",
        "path": str(layout.source_root),
        "files": file_manifest(layout.source_root),
    }


def ensure_safe_work_root(
    work_root: Path,
    layout: ProjectLayout,
) -> None:
    resolved_work = work_root.resolve()
    if layout.kind == "epro2":
        archive = layout.index_path.resolve()
        if (
            resolved_work == archive
            or resolved_work == archive.parent
        ):
            raise ValueError(
                "work root must not be the source archive or its folder"
            )
        return
    resolved_source = layout.source_root.resolve()
    if (
        resolved_work == resolved_source
        or resolved_source in resolved_work.parents
        or resolved_work in resolved_source.parents
    ):
        raise ValueError(
            "work root must not overlap the source project"
        )


def to_windows_path(path: Path | str) -> str:
    value = str(path)
    if os.name == "nt":
        return value
    try:
        completed = subprocess.run(
            ["wslpath", "-w", value],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
            timeout=15,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            return completed.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    match = re.match(r"^/mnt/([A-Za-z])/(.*)$", value)
    if match:
        return f"{match.group(1).upper()}:\\" + match.group(2).replace(
            "/", "\\"
        )
    return value


def to_posix_path(value: str) -> str:
    text = value.strip().replace("\\", "/")
    match = re.match(r"^([A-Za-z]):/(.*)$", text)
    if match:
        return f"/mnt/{match.group(1).lower()}/{match.group(2)}"
    return text


def run_windows_cli(
    cli_path: str,
    arguments: list[str],
    *,
    timeout: int = 120,
) -> dict[str, Any]:
    if os.name == "nt":
        command = [cli_path, *arguments]
        completed = subprocess.run(
            command,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    else:
        executable = to_windows_path(cli_path)
        escaped = [executable, *arguments]
        ps_parts = []
        for part in escaped:
            ps_parts.append("'" + part.replace("'", "''") + "'")
        script = (
            "[Console]::OutputEncoding="
            "New-Object System.Text.UTF8Encoding($false); "
            "$OutputEncoding=[Console]::OutputEncoding; "
            "& " + " ".join(ps_parts) + " | Out-String -Width 4096"
        )
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                script,
            ],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    payload = parse_json_output(completed.stdout)
    if completed.returncode != 0 or payload is None:
        raise RuntimeError(
            f"EDA CLI failed: {' '.join(arguments)}\n"
            f"stdout:\n{completed.stdout}\n"
            f"stderr:\n{completed.stderr}"
        )
    if payload.get("ok") is not True:
        raise RuntimeError(
            f"EDA CLI rejected command: {' '.join(arguments)}\n"
            f"{json.dumps(payload, ensure_ascii=False)}"
        )
    return payload


def default_work_root() -> Path:
    override = os.environ.get("EDA_MUTATION_WORK_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    temp_value = ""
    if os.name != "nt":
        try:
            completed = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-Command",
                    "[IO.Path]::GetTempPath()",
                ],
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                check=False,
                timeout=15,
            )
            if completed.returncode == 0:
                temp_value = completed.stdout.strip()
                if temp_value:
                    converted = subprocess.run(
                        ["wslpath", "-u", temp_value],
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        capture_output=True,
                        check=False,
                        timeout=15,
                    )
                    if converted.returncode == 0:
                        temp_value = converted.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            temp_value = ""
    if temp_value:
        candidate = Path(temp_value) / "eda-fixer-mutations"
        candidate.mkdir(parents=True, exist_ok=True)
        return candidate
    fallback = Path(tempfile.gettempdir()) / "eda-fixer-mutations"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def replace_epro2_log(
    source_archive: Path,
    target_archive: Path,
    source_member: str,
    new_log_text: str,
) -> None:
    target_archive.parent.mkdir(parents=True, exist_ok=True)
    replacement = new_log_text.encode("utf-8")
    with zipfile.ZipFile(source_archive, "r") as source:
        with zipfile.ZipFile(target_archive, "w") as target:
            for info in source.infolist():
                if info.is_dir():
                    target.writestr(info, b"")
                    continue
                data = (
                    replacement
                    if info.filename == source_member
                    else source.read(info.filename)
                )
                target.writestr(info, data)


def layout_source_text(
    layout: ProjectLayout,
    project_path: Path | None = None,
) -> tuple[Path, str]:
    if layout.kind == "epro2":
        archive = project_path or layout.index_path
        member, text = read_epro2_log(archive)
        return Path(member), text
    source_file = (
        project_path / layout.source_relpath
        if project_path is not None
        else layout.source_file
    )
    return source_file, source_file.read_text(encoding="utf-8")


def prepare_project_copy(
    layout: ProjectLayout,
    destination: Path,
    project_name: str,
    insertion_lines: list[str] | None = None,
) -> Path:
    if destination.exists():
        raise FileExistsError(destination)
    if layout.kind == "epro2":
        destination.mkdir(parents=True)
        target_archive = destination / f"{project_name}.epro2"
        if not insertion_lines:
            shutil.copy2(layout.index_path, target_archive)
            return target_archive
        member, text = read_epro2_log(layout.index_path)
        view = analyze_document(
            Path(member),
            layout.sheet_uuid,
            text=text,
        )
        newline = "\r\n" if "\r\n" in text else "\n"
        raw_lines = text.splitlines()
        combined = (
            raw_lines[: view.insert_line]
            + list(insertion_lines)
            + raw_lines[view.insert_line :]
        )
        replace_epro2_log(
            layout.index_path,
            target_archive,
            member,
            newline.join(combined) + newline,
        )
        return target_archive

    shutil.copytree(
        layout.source_root,
        destination,
        symlinks=False,
    )
    old_index = destination / layout.index_path.name
    new_index = destination / f"{project_name}.eprj3"
    old_index.rename(new_index)
    index_data = load_json(new_index)
    index_data["name"] = project_name
    write_json(new_index, index_data)

    if insertion_lines:
        source_file = destination / layout.source_relpath
        text = source_file.read_text(encoding="utf-8")
        newline = "\r\n" if "\r\n" in text else "\n"
        raw_lines = text.splitlines()
        view = analyze_document(source_file, layout.sheet_uuid)
        combined = (
            raw_lines[: view.insert_line]
            + list(insertion_lines)
            + raw_lines[view.insert_line :]
        )
        source_file.write_text(
            newline.join(combined) + newline,
            encoding="utf-8",
        )
    return new_index


def validate_applied_mutation(
    source_file: Path,
    sheet_uuid: str,
    plan: MutationPlan,
    text: str | None = None,
) -> None:
    view = analyze_document(source_file, sheet_uuid, text=text)
    if plan.mutation_id in {
        "duplicate_designator",
        "unassigned_designator",
    }:
        attr_id = str(plan.metadata.get("attributeRecordId") or "")
        record = view.effective.get(("ATTR", attr_id))
        if record is None:
            raise RuntimeError(
                f"{plan.mutation_id}: updated ATTR is not effective"
            )
        expected = str(plan.metadata.get("mutatedDesignator") or "")
        actual = str(record.inner.get("value") or "")
        if actual != expected:
            raise RuntimeError(
                f"{plan.mutation_id}: expected designator {expected!r}, "
                f"got {actual!r}"
            )
    elif plan.mutation_id == "disconnect_connected_pin":
        deleted_line_ids = plan.metadata.get("deletedLineIds") or []
        for line_id in deleted_line_ids:
            if ("LINE", str(line_id)) in view.effective:
                raise RuntimeError(
                    f"{plan.mutation_id}: LINE {line_id} is still active"
                )
    elif plan.mutation_id in {
        "inject_dangling_wire",
        "inject_floating_wire",
    }:
        wire_id = str(plan.metadata.get("wireId") or "")
        if ("WIRE", wire_id) not in view.effective:
            raise RuntimeError(
                f"{plan.mutation_id}: new WIRE {wire_id} is not active"
            )
        for line_id in plan.metadata.get("lineIds") or []:
            if ("LINE", str(line_id)) not in view.effective:
                raise RuntimeError(
                    f"{plan.mutation_id}: new LINE {line_id} is not active"
                )
        if plan.mutation_id == "inject_dangling_wire":
            net_attr_id = str(
                plan.metadata.get("netAttrId") or ""
            )
            net_attr = view.effective.get(("ATTR", net_attr_id))
            if net_attr is None or net_attr.inner.get("key") != "NET":
                raise RuntimeError(
                    f"{plan.mutation_id}: NET attribute "
                    f"{net_attr_id} is not active"
                )
            for deleted_line_id in (
                plan.metadata.get("deletedLineIds") or []
            ):
                if ("LINE", str(deleted_line_id)) in view.effective:
                    raise RuntimeError(
                        f"{plan.mutation_id}: deleted LINE "
                        f"{deleted_line_id} is still active"
                    )


def issue_key(issue: dict[str, Any]) -> str:
    fingerprint = str(issue.get("fingerprint") or "")
    if fingerprint:
        return fingerprint
    primitive_ids = sorted(
        str(value)
        for value in (issue.get("primitiveIds") or [])
        if isinstance(value, (str, int))
    )
    return "|".join(
        [
            str(issue.get("code") or ""),
            str(issue.get("designator") or ""),
            str(issue.get("net") or ""),
            ",".join(primitive_ids),
        ]
    )


def issue_map(detect: dict[str, Any]) -> dict[str, dict[str, Any]]:
    issues = detect.get("issues")
    if not isinstance(issues, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for issue in issues:
        if isinstance(issue, dict):
            result[issue_key(issue)] = issue
    return result


def issue_code_counts(detect: dict[str, Any]) -> dict[str, int]:
    counts = Counter(
        str(issue.get("code") or "UNKNOWN")
        for issue in issue_map(detect).values()
    )
    return dict(sorted(counts.items()))


def issue_matches_plan(
    issue: dict[str, Any],
    plan: MutationPlan,
) -> bool:
    observed_codes = {
        str(issue.get("code") or ""),
        str(issue.get("rule") or ""),
    }
    if not observed_codes.intersection(plan.expected_codes):
        return False
    primitive_ids = {
        str(value)
        for value in (issue.get("primitiveIds") or [])
        if isinstance(value, (str, int))
    }
    expected_primitive_ids = set(plan.expected_primitive_ids)
    evidence = issue.get("evidence")
    if not isinstance(evidence, dict):
        evidence = {}

    if plan.expected_pin_number:
        designator = str(
            issue.get("designator")
            or evidence.get("designator")
            or ""
        )
        pin_number = str(
            evidence.get("pinNumber")
            or evidence.get("pin_number")
            or ""
        )
        if (
            plan.expected_designator
            and designator == plan.expected_designator
            and pin_number == plan.expected_pin_number
        ):
            return True
        if expected_primitive_ids and primitive_ids:
            return bool(expected_primitive_ids & primitive_ids)
        return False

    if plan.expected_designator:
        if str(issue.get("designator") or "") == plan.expected_designator:
            return True
    if expected_primitive_ids:
        if primitive_ids:
            return bool(expected_primitive_ids & primitive_ids)
        return False
    return True


def compact_issue(issue: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": issue.get("code"),
        "rule": issue.get("rule", ""),
        "designator": issue.get("designator", ""),
        "net": issue.get("net", ""),
        "fingerprint": issue.get("fingerprint", ""),
        "primitiveIds": list(issue.get("primitiveIds") or [])[:8],
        "source": issue.get("source", ""),
    }


def evaluate_detection(
    plan: MutationPlan,
    baseline_detect: dict[str, Any],
    mutated_detect: dict[str, Any],
) -> dict[str, Any]:
    baseline = issue_map(baseline_detect)
    mutated = issue_map(mutated_detect)
    identical_to_baseline = set(baseline) == set(mutated)
    new_issues = [
        issue for key, issue in mutated.items() if key not in baseline
    ]
    resolved_issues = [
        issue for key, issue in baseline.items() if key not in mutated
    ]
    matched = [
        issue for issue in new_issues if issue_matches_plan(issue, plan)
    ]
    failures: list[str] = []
    if not matched:
        new_codes = sorted(
            {
                str(issue.get("code") or "UNKNOWN")
                for issue in new_issues
            }
        )
        failures.append(
            "no new issue matched expected codes "
            f"{plan.expected_codes}; new codes: {new_codes}"
            + (
                "; detection is identical to baseline"
                if identical_to_baseline
                else ""
            )
        )
    return {
        "status": "caught" if matched else "missed",
        "detectionIdenticalToBaseline": identical_to_baseline,
        "baselineIssueCount": len(baseline),
        "mutatedIssueCount": len(mutated),
        "newIssueCount": len(new_issues),
        "resolvedIssueCount": len(resolved_issues),
        "baselineCodeCounts": issue_code_counts(baseline_detect),
        "mutatedCodeCounts": issue_code_counts(mutated_detect),
        "newIssues": [compact_issue(issue) for issue in new_issues[:40]],
        "matchedIssues": [compact_issue(issue) for issue in matched[:20]],
        "resolvedIssues": [
            compact_issue(issue) for issue in resolved_issues[:20]
        ],
        "failures": failures,
    }


def run_detect(
    index_path: Path,
    layout: ProjectLayout,
    cli_path: str,
    timeout: int,
    session_id: str = "",
) -> dict[str, Any]:
    env = os.environ.copy()
    env["EDA_CLI"] = cli_path
    if session_id:
        env["EDA_FIXER_SESSION_ID"] = session_id
    command = [
        sys.executable,
        str(DETECT_ALL),
        "--project",
        str(index_path),
        "--schematic",
        layout.schematic_name,
        "--page",
        layout.page_name,
    ]
    completed = subprocess.run(
        command,
        cwd=str(ROOT),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        timeout=timeout,
    )
    payload = parse_json_output(completed.stdout)
    if completed.returncode != 0 or payload is None:
        raise RuntimeError(
            "detect_all.py failed\n"
            f"stdout:\n{completed.stdout[-4000:]}\n"
            f"stderr:\n{completed.stderr[-4000:]}"
        )
    return payload


def run_managed_detection(
    project_index: Path,
    layout: ProjectLayout,
    cli_path: str,
    timeout: int,
    headless: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    open_arguments = [
        "open",
        "--path",
        to_windows_path(project_index),
    ]
    if headless:
        open_arguments.append("--headless")
    opened = run_windows_cli(
        cli_path,
        open_arguments,
        timeout=max(60, min(timeout, 180)),
    )
    value = opened.get("value")
    session_id = (
        str(value.get("sessionId") or "")
        if isinstance(value, dict)
        else ""
    )
    if not session_id:
        raise RuntimeError("EDA open did not return a sessionId")

    cleanup: dict[str, Any] = {
        "sessionId": session_id,
        "closed": False,
        "error": "",
    }
    try:
        detect = run_detect(
            project_index,
            layout,
            cli_path,
            timeout,
            session_id=session_id,
        )
        return detect, cleanup
    finally:
        try:
            run_windows_cli(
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
            cleanup["closed"] = True
        except Exception as error:  # noqa: BLE001 - cleanup must not mask
            cleanup["error"] = str(error)


def rate(part: int, total: int) -> float | None:
    return round(part / total, 4) if total else None


def build_report(
    *,
    mode: str,
    layout: ProjectLayout,
    baseline_detect: dict[str, Any] | None,
    plans: list[MutationPlan],
    results: list[dict[str, Any]],
    source_unchanged: bool,
    cleanup_errors: list[str],
    work_root: Path,
    kept_workspace: str,
) -> dict[str, Any]:
    if mode == "dry-run":
        cases = [plan.to_dict() for plan in plans]
        planned = sum(1 for item in cases if item["status"] == "planned")
        skipped = len(cases) - planned
        summary = {
            "mutationCount": len(cases),
            "planned": planned,
            "evaluatedCount": 0,
            "caught": 0,
            "missed": 0,
            "skipped": skipped,
            "errors": 0,
            "catchRate": None,
            "detectionRecall": None,
            "sourceUnchanged": source_unchanged,
        }
    else:
        cases = results
        caught = sum(1 for item in cases if item["status"] == "caught")
        missed = sum(1 for item in cases if item["status"] == "missed")
        skipped = sum(1 for item in cases if item["status"] == "skipped")
        errors = sum(1 for item in cases if item["status"] == "error")
        evaluated = caught + missed + errors
        summary = {
            "mutationCount": len(cases),
            "planned": evaluated + skipped,
            "evaluatedCount": evaluated,
            "caught": caught,
            "missed": missed,
            "skipped": skipped,
            "errors": errors,
            "catchRate": rate(caught, evaluated),
            "detectionRecall": rate(caught, evaluated),
            "sourceUnchanged": source_unchanged,
        }

    baseline = baseline_detect if isinstance(baseline_detect, dict) else {}
    return {
        "schemaVersion": SCHEMA_VERSION,
        "mode": mode,
        "generatedAtUnix": int(time.time()),
        "project": {
            "projectKind": layout.kind,
            "sourcePath": str(layout.index_path),
            "sourceRoot": str(layout.source_root),
            "indexFile": layout.index_path.name,
            "schematicName": layout.schematic_name,
            "pageName": layout.page_name,
            "sheetUuid": layout.sheet_uuid,
            "sourceFile": layout.source_relpath.as_posix(),
            "workRoot": str(work_root),
            "baselineIssueCount": len(issue_map(baseline)),
            "baselineCodeCounts": issue_code_counts(baseline),
        },
        "summary": summary,
        "cases": cases,
        "survivors": [
            item
            for item in cases
            if item["status"] in {"missed", "error"}
        ],
        "cleanup": {
            "sessionErrors": cleanup_errors,
            "keptWorkspace": kept_workspace,
        },
        "repairSuccess": "not-evaluated",
        "limitations": [
            "Mutations are injected only into temporary copies of "
            ".eprj3 folders or .epro2 archives.",
            "Temporary copies use hidden headless EDA sessions by default.",
            "Source project hashes are checked before and after the run.",
            "This layer verifies deterministic detection, not repair "
            "success or rollback; those remain separate evaluations.",
        ],
    }


def markdown_escape(value: Any) -> str:
    return str(value if value is not None else "").replace(
        "|", "\\|"
    ).replace("\n", " ")


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    project = report["project"]
    generated = time.strftime(
        "%Y-%m-%d %H:%M:%S",
        time.localtime(report["generatedAtUnix"]),
    )
    rate_text = (
        "未评估"
        if summary["catchRate"] is None
        else f"{summary['catchRate'] * 100:.1f}%"
    )
    lines = [
        "# EDA AI Fixer 真实工程变异报告",
        "",
        f"- 模式：`{report['mode']}`",
        f"- 生成时间：{generated}",
        f"- 工程格式：`{project['projectKind']}`",
        f"- 原理图：`{project['schematicName']}` / "
        f"`{project['pageName']}`",
        f"- 源工程保持不变：`{summary['sourceUnchanged']}`",
        f"- 基线问题数：{project['baselineIssueCount']}",
        f"- 变异用例：{summary['mutationCount']}",
        f"- 已评估：{summary['evaluatedCount']}",
        f"- 检出：{summary['caught']}，漏检：{summary['missed']}，"
        f"跳过：{summary['skipped']}，错误：{summary['errors']}",
        f"- 检出率：{rate_text}",
        "",
        "## 变异结果",
        "",
        "| 变异 | 状态 | 预期问题码 | 新增问题 | 说明 |",
        "| --- | --- | --- | ---: | --- |",
    ]
    for item in report["cases"]:
        lines.append(
            "| "
            + " | ".join(
                [
                    markdown_escape(item.get("id")),
                    markdown_escape(item.get("status")),
                    markdown_escape(
                        ", ".join(item.get("expectedIssueCodes") or [])
                    ),
                    markdown_escape(
                        item.get("newIssueCount", "dry-run")
                    ),
                    markdown_escape(item.get("description")),
                ]
            )
            + " |"
        )

    lines.extend(["", "## Survivors", ""])
    survivors = report["survivors"]
    if not survivors:
        lines.append("无。")
    else:
        for item in survivors:
            failures = "; ".join(item.get("failures") or [])
            lines.append(
                f"- `{item.get('id')}`：{item.get('status')}；{failures}"
            )

    cleanup = report["cleanup"]
    lines.extend(
        [
            "",
            "## 清理与安全",
            "",
            f"- 会话清理错误：{len(cleanup['sessionErrors'])}",
            f"- 保留的临时目录："
            f"`{cleanup['keptWorkspace'] or '无'}`",
            "",
            "## 范围限制",
            "",
        ]
    )
    for limitation in report["limitations"]:
        lines.append(f"- {limitation}")
    lines.append("")
    return "\n".join(lines)


def discover_project_path(
    explicit: str,
    search_root: Path | None = None,
) -> Path:
    if explicit.strip():
        path = Path(explicit).expanduser().resolve()
        if not path.exists():
            raise FileNotFoundError(f"project path not found: {path}")
        return path
    environment_path = os.environ.get(
        "EDA_MUTATION_PROJECT", ""
    ).strip()
    if environment_path:
        return discover_project_path(environment_path)

    cwd = (search_root or Path.cwd()).resolve()
    candidates: list[Path] = []
    for pattern in ("*.eprj3", "*.epro2"):
        candidates.extend(
            item.resolve()
            for item in cwd.glob(pattern)
            if item.is_file()
        )
    for child in sorted(cwd.iterdir()):
        if not child.is_dir():
            continue
        indexes = [
            item for item in child.glob("*.eprj3")
            if item.is_file()
        ]
        if len(indexes) == 1:
            candidates.append(child.resolve())
    unique = sorted({item for item in candidates})
    if len(unique) == 1:
        return unique[0]
    if not unique:
        raise FileNotFoundError(
            "未自动找到 .eprj3/.epro2 工程；请在工程目录运行，"
            "或显式传入工程路径，或设置 EDA_MUTATION_PROJECT"
        )
    listing = "\n".join(f"  - {item}" for item in unique)
    raise ValueError(
        "当前目录发现多个工程，请显式指定一个：\n" + listing
    )


def discover_eda_cli(explicit: str) -> str:
    candidates: list[Path] = []
    names = (
        "lceda-pro",
        "easyeda-pro",
        "lceda-pro.exe",
        "easyeda-pro.exe",
    )

    def add(raw: str) -> None:
        text = raw.strip()
        if not text:
            return
        if "/" not in text and "\\" not in text:
            resolved = shutil.which(text)
            if resolved:
                candidates.append(Path(resolved))
        candidates.append(Path(text).expanduser())

    if explicit:
        add(explicit)
        if not any(
            item.is_file() for item in candidates
        ):
            raise FileNotFoundError(
                f"EDA CLI not found at explicit path: {explicit}"
            )
        return str(
            next(item for item in candidates if item.is_file())
        )

    add(os.environ.get("EDA_CLI", ""))
    for name in names:
        resolved = shutil.which(name)
        if resolved:
            candidates.append(Path(resolved))

    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        for product in ("lceda-pro", "easyeda-pro"):
            for executable in names[2:]:
                add(
                    str(
                        Path(local_app_data)
                        / "Programs"
                        / product
                        / executable
                    )
                )

    patterns = (
        "/mnt/[a-z]/Users/*/AppData/Local/Programs/"
        "lceda-pro/lceda-pro.exe",
        "/mnt/[a-z]/Users/*/AppData/Local/Programs/"
        "easyeda-pro/easyeda-pro.exe",
        "/mnt/[a-z]/Program Files/lceda-pro/lceda-pro.exe",
        "/mnt/[a-z]/Program Files/easyeda-pro/easyeda-pro.exe",
        "/mnt/[a-z]/Program Files (x86)/lceda-pro/lceda-pro.exe",
    )
    for pattern in patterns:
        for value in glob.glob(pattern):
            candidates.append(Path(value))

    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_file():
            return str(candidate)
    raise FileNotFoundError(
        "无法自动定位嘉立创 EDA CLI；请使用 --cli 指定路径，"
        "或设置环境变量 EDA_CLI"
    )


def parse_arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run real project mutation checks on any .eprj3 or .epro2 "
            "project"
        )
    )
    parser.add_argument(
        "project_path",
        nargs="?",
        default="",
        help=".eprj3 folder/index or .epro2 archive",
    )
    parser.add_argument(
        "--project",
        dest="project_option",
        default="",
        help="Optional alternative to the positional project argument",
    )
    parser.add_argument("--schematic", default="")
    parser.add_argument("--page", default="")
    parser.add_argument(
        "--cli",
        default="",
        help="EDA CLI path; otherwise EDA_CLI/PATH/common installs",
    )
    parser.add_argument(
        "--baseline-detect",
        default="",
        help="Use an existing detect JSON instead of running a baseline",
    )
    parser.add_argument(
        "--mutations",
        default="",
        help="Comma-separated mutation ids; default runs all applicable",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / "build" / "project-mutation-report"),
    )
    parser.add_argument(
        "--work-root",
        default="",
        help="Windows-accessible temporary directory root",
    )
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--keep-workspace", action="store_true")
    parser.add_argument(
        "--visible-sessions",
        action="store_true",
        help="Show temporary project windows instead of using headless sessions",
    )
    return parser.parse_args(argv)


def selected_mutations(raw: str) -> set[str]:
    if not raw.strip():
        return set(MUTATION_IDS)
    selected = {
        item.strip()
        for item in raw.split(",")
        if item.strip()
    }
    unknown = sorted(selected - set(MUTATION_IDS))
    if unknown:
        raise ValueError(f"unknown mutation id(s): {unknown}")
    return selected


def main(argv: list[str] | None = None) -> int:
    args = parse_arguments(sys.argv[1:] if argv is None else argv)
    if args.project_path and args.project_option:
        raise ValueError(
            "pass the project either positionally or via --project, not both"
        )
    project_path = discover_project_path(
        args.project_option or args.project_path
    )
    layout = resolve_project_layout(
        str(project_path), args.schematic, args.page
    )
    selected = selected_mutations(args.mutations)
    source_before = source_snapshot(layout)

    baseline_detect: dict[str, Any] | None = None
    if args.baseline_detect:
        baseline_detect = load_json(
            Path(args.baseline_detect).expanduser().resolve()
        )
        if not isinstance(baseline_detect, dict):
            raise ValueError("baseline detect file must be a JSON object")

    work_root = (
        Path(args.work_root).expanduser().resolve()
        if args.work_root
        else default_work_root()
    )
    work_root.mkdir(parents=True, exist_ok=True)
    ensure_safe_work_root(work_root, layout)
    cli_path = ""
    if not args.dry_run:
        cli_path = discover_eda_cli(args.cli)

    run_root = Path(
        tempfile.mkdtemp(
            prefix="eda-fixer-project-",
            dir=str(work_root),
        )
    )
    run_token = hashlib.sha256(
        str(run_root).encode("utf-8")
    ).hexdigest()[:8]
    created_sessions: list[dict[str, Any]] = []
    cleanup_errors: list[str] = []
    results: list[dict[str, Any]] = []
    keep_workspace = bool(args.keep_workspace)

    try:
        if layout.kind == "epro2":
            execution_layout = convert_epro2_to_eprj3(
                layout,
                run_root / "converted-source",
                f"source_{run_token}",
            )
        else:
            execution_layout = layout
        view_path, source_text = layout_source_text(
            execution_layout
        )
        view = analyze_document(
            view_path,
            execution_layout.sheet_uuid,
            text=source_text,
        )

        if args.dry_run:
            plans = build_all_mutation_plans(
                view, baseline_detect, selected
            )
            results = [plan.to_dict() for plan in plans]
            mode = "dry-run"
        else:
            mode = "real-project-copy"
            if baseline_detect is None:
                print(
                    "[eprj3-mutation] 运行基线检测...",
                    file=sys.stderr,
                    flush=True,
                )
                baseline_name = f"baseline_{run_token}"
                baseline_index = prepare_project_copy(
                    execution_layout,
                    run_root / baseline_name,
                    baseline_name,
                )
                baseline_detect, session_info = run_managed_detection(
                    baseline_index,
                    execution_layout,
                    cli_path,
                    args.timeout,
                    headless=not args.visible_sessions,
                )
                created_sessions.append(session_info)
                if not session_info["closed"]:
                    cleanup_errors.append(
                        str(session_info["error"])
                    )

            plans = build_all_mutation_plans(
                view, baseline_detect, selected
            )
            for plan in plans:
                preview = plan.to_dict()
                if not plan.planned:
                    results.append(preview)
                    continue
                print(
                    f"[eprj3-mutation] 运行 {plan.mutation_id}...",
                    file=sys.stderr,
                    flush=True,
                )
                case_name = (
                    f"{plan.mutation_id}_{run_token}"
                )
                case_index = prepare_project_copy(
                    execution_layout,
                    run_root / case_name,
                    case_name,
                    insertion_lines=plan.lines,
                )
                mutated_view_path = (
                    run_root
                    / case_name
                    / execution_layout.source_relpath
                )
                validate_applied_mutation(
                    mutated_view_path,
                    execution_layout.sheet_uuid,
                    plan,
                )
                case_result = dict(preview)
                case_result["status"] = "error"
                case_result["failures"] = []
                try:
                    mutated_detect, session_info = (
                        run_managed_detection(
                            case_index,
                            execution_layout,
                            cli_path,
                            args.timeout,
                            headless=not args.visible_sessions,
                        )
                    )
                    created_sessions.append(session_info)
                    if not session_info["closed"]:
                        cleanup_errors.append(
                            str(session_info["error"])
                        )
                    evaluation = evaluate_detection(
                        plan,
                        baseline_detect,
                        mutated_detect,
                    )
                    case_result.update(evaluation)
                except Exception as error:  # noqa: BLE001
                    case_result["status"] = "error"
                    case_result["failures"] = [str(error)]
                results.append(case_result)
    finally:
        source_after = source_snapshot(layout)
        source_unchanged = source_after == source_before
        if cleanup_errors:
            keep_workspace = True
        if not keep_workspace:
            resolved_run = run_root.resolve()
            resolved_work = work_root.resolve()
            if resolved_work in resolved_run.parents:
                shutil.rmtree(resolved_run, ignore_errors=True)
        kept_workspace = (
            str(run_root) if keep_workspace and run_root.exists() else ""
        )

    report = build_report(
        mode=mode,
        layout=layout,
        baseline_detect=baseline_detect,
        plans=plans,
        results=results if mode != "dry-run" else [],
        source_unchanged=source_unchanged,
        cleanup_errors=cleanup_errors,
        work_root=work_root,
        kept_workspace=kept_workspace,
    )
    if args.output_dir:
        output_dir = Path(args.output_dir).expanduser().resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        write_json(output_dir / "mutation-report.json", report)
        (output_dir / "mutation-report.md").write_text(
            render_markdown(report),
            encoding="utf-8",
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))

    summary = report["summary"]
    if not source_unchanged:
        return 1
    if mode == "dry-run":
        return 0
    failed = (
        summary["missed"] > 0
        or summary["errors"] > 0
    )
    return 1 if failed else 0


def cli_entry() -> int:
    try:
        return main()
    except (
        FileNotFoundError,
        ValueError,
        RuntimeError,
        OSError,
        zipfile.BadZipFile,
    ) as error:
        print(f"[mutation] 错误: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(cli_entry())
