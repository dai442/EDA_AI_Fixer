#!/usr/bin/env python3
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
CONTEXT_BIN = ROOT / "build" / "context"
DETECT_BIN = ROOT / "build" / "detect"
DEFAULT_SUBPROCESS_TIMEOUT_SECONDS = 900

PCB_SOURCES = {"pcb", "pcb-dfm", "pcb-cross-stage"}
SUM_FIELDS = {
    "viaCount", "analyzedViaPairs", "skippedBlindViaPairs",
    "trackCount", "arcCount", "padCount", "unsupportedPadCount",
    "pourCount", "pouredCount", "unmappedPouredCount",
    "pouredGridFillCount", "primitiveFillCount",
    "primitiveFillUnsupportedCount",
    "pouredCopperSurfaceCount", "pouredEdgeCheckSkipped",
    "boardOutlineCount", "boardEdgeDiagnostics",
    "planeDiagnostics", "dfmDiagnostics", "thinTraceCount",
    "viaInPadCount", "powerTraceTooNarrowCount",
    "pcbDecouplingTooFarCount", "blindViaCount",
    "crossStageDiagnostics", "diagnostics", "diffPairDiagnostics",
    "highLowVoltageDiagnostics", "highLowVoltageGroupCount",
    "highLowVoltageViolatingPairs",
    "highLowVoltageOverlappingPairs",
    "highLowVoltageLayerSkippedPairs",
    "highLowVoltageCandidateCount",
    "highLowVoltageHighObjects", "highLowVoltageLowObjects",
    "highLowVoltageAnalyzedPairs", "highLowVoltageExcludedObjects",
    "highLowVoltageUnsupportedObjects",
}


def parse_json_output(text):
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
            return value
        except json.JSONDecodeError:
            continue
    return None


def normalize_project_path(value):
    text = str(value or "").strip()
    while (
        len(text) >= 2
        and text[0] == text[-1]
        and text[0] in {'"', "'"}
    ):
        text = text[1:-1].strip()
    if os.name != "nt" and re.match(r"^[A-Za-z]:[\\/]", text):
        text = "/mnt/" + text[0].lower() + text[2:].replace("\\", "/")
    return text


def subprocess_timeout_seconds():
    raw = os.environ.get(
        "EDA_FIXER_SUBPROCESS_TIMEOUT_SECONDS", ""
    ).strip()
    if not raw:
        return DEFAULT_SUBPROCESS_TIMEOUT_SECONDS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_SUBPROCESS_TIMEOUT_SECONDS
    if value < 1 or value > 86400:
        return DEFAULT_SUBPROCESS_TIMEOUT_SECONDS
    return value


def run_json(command, timeout=None, stream_stderr=False, env=None):
    if timeout is None:
        timeout = subprocess_timeout_seconds()
    options = {
        "cwd": str(ROOT),
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "check": False,
    }
    if env is not None:
        options["env"] = env
    if stream_stderr:
        options["stdout"] = subprocess.PIPE
        options["stderr"] = None
    else:
        options["capture_output"] = True
    result = subprocess.run(
        [str(part) for part in command],
        **options,
    )
    payload = parse_json_output(result.stdout)
    if result.returncode != 0 or not isinstance(payload, dict):
        stderr_text = result.stderr or ""
        raise RuntimeError(
            f"command failed: {' '.join(str(part) for part in command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{stderr_text}"
        )
    return payload


def _parse_log_records(text):
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or "||" not in line:
            continue
        outer_text, inner_text = line.split("||", 1)
        inner_text = inner_text.rstrip("|")
        try:
            outer = json.loads(outer_text)
            inner = json.loads(inner_text)
        except json.JSONDecodeError:
            continue
        if isinstance(outer, dict) and isinstance(inner, dict):
            yield outer, inner


def _load_project_log_records(project_path):
    project = Path(normalize_project_path(project_path))
    records = []
    max_size = 128 * 1024 * 1024

    if project.is_file() and project.suffix.lower() == ".eprj3":
        project = project.parent

    if project.is_file() and zipfile.is_zipfile(project):
        with zipfile.ZipFile(project) as archive:
            for info in archive.infolist():
                if info.is_dir() or info.file_size <= 0 or info.file_size > max_size:
                    continue
                try:
                    data = archive.read(info.filename).decode("utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                records.extend(_parse_log_records(data))
        return records

    if project.is_dir():
        for file_path in project.rglob("*"):
            if not file_path.is_file() or file_path.stat().st_size > max_size:
                continue
            try:
                data = file_path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            records.extend(_parse_log_records(data))
    return records


def project_designator_inventory(project_path):
    pattern = re.compile(r"^[A-Za-z]+[0-9]+$")
    designators = set()
    for outer, inner in _load_project_log_records(project_path):
        if str(outer.get("type", "")) != "ATTR":
            continue
        if str(inner.get("key", "")) != "Designator":
            continue
        value = inner.get("value")
        if isinstance(value, str) and pattern.fullmatch(value):
            designators.add(value)
    return sorted(designators)


def enrich_project_designators(result, project_path):
    result["projectDesignators"] = project_designator_inventory(
        project_path
    )
    return result


def load_project_component_metadata(project_path):
    records = _load_project_log_records(project_path)
    component_ids = set()
    attributes = []
    device_attributes = {}
    current_doc_type = ""
    current_doc_uuid = ""

    for outer, inner in records:
        record_type = str(outer.get("type", ""))
        if record_type == "DOCHEAD":
            current_doc_type = str(inner.get("docType", ""))
            current_doc_uuid = str(inner.get("uuid", ""))
            continue
        if record_type == "COMPONENT":
            component_id = str(outer.get("id", ""))
            if component_id:
                component_ids.add(component_id)
        elif record_type == "ATTR":
            attributes.append(inner)
        elif current_doc_type == "DEVICE" and record_type == "META":
            attrs = inner.get("attributes")
            if current_doc_uuid and isinstance(attrs, dict):
                device_attributes[current_doc_uuid] = attrs

    designators = {}
    devices = {}
    for attr in attributes:
        parent_id = str(attr.get("parentId", ""))
        if parent_id not in component_ids:
            continue
        key = str(attr.get("key", ""))
        value = attr.get("value")
        if key == "Designator" and isinstance(value, str):
            designators[parent_id] = value
        elif key == "Device" and isinstance(value, str):
            devices[parent_id] = value

    metadata = {}
    for component_id, designator in designators.items():
        device_uuid = devices.get(component_id, "")
        attrs = device_attributes.get(device_uuid, {})
        if not isinstance(attrs, dict):
            attrs = {}
        value = attrs.get("Value", "")
        name = attrs.get("Name", "")
        device_name = attrs.get("DeviceName", "")
        manufacturer_part = attrs.get("Manufacturer Part", "")
        if value or name or device_name or manufacturer_part:
            metadata[designator] = {
                "Value": value,
                "Name": name,
                "DeviceName": device_name,
                "Device": attrs.get("Device", ""),
                "manufacturerPart": manufacturer_part,
            }
    return metadata


def enrich_pcb_orphan_metadata(result, project_path):
    metadata = load_project_component_metadata(project_path)
    if not metadata:
        return result
    placeholder = re.compile(r"^=\{[^}]+\}$")
    for issue in result.get("issues", []):
        if issue.get("code") != "PCB_ORPHAN_COMPONENT":
            continue
        designator = str(issue.get("designator", ""))
        info = metadata.get(designator)
        if not info:
            continue
        evidence = issue.setdefault("evidence", {})
        current_name = str(evidence.get("componentName", "")).strip()
        resolved_name = first_nonempty(
            info.get("Value"),
            info.get("Name"),
            info.get("DeviceName"),
            info.get("manufacturerPart"),
        )
        if resolved_name and (not current_name or placeholder.match(current_name)):
            evidence["componentName"] = resolved_name
        info["resolvedDisplayName"] = resolved_name
        evidence["pcbProperties"] = info
        evidence["resolvedFromProjectArchive"] = True

        intent_evidence = issue.get("intentEvidence")
        if isinstance(intent_evidence, dict) and resolved_name:
            intent_name = str(intent_evidence.get("componentName", "")).strip()
            if not intent_name or placeholder.match(intent_name):
                intent_evidence["componentName"] = resolved_name
    return result


def first_nonempty(*values):
    placeholder = re.compile(r"^=\{[^}]+\}$")
    for value in values:
        if not isinstance(value, str):
            continue
        text = value.strip()
        if text and not placeholder.match(text):
            return text
    return ""


def pcb_fingerprint_scope(report, index):
    pcb_uuid = str(report.get("pcbUuid") or "").strip()
    if pcb_uuid:
        return "uuid:" + quote(pcb_uuid, safe="")
    pcb_name = str(report.get("pcbName") or "").strip()
    if pcb_name:
        return f"name:{quote(pcb_name, safe='')}:index:{index}"
    return f"index:{index}"


def merge_detections(results):
    if not results:
        raise ValueError("no detection results")
    if len(results) == 1:
        return results[0]

    base = dict(results[0])
    board_reports = []
    merged_issues = [
        dict(issue) for issue in base.get("issues", [])
        if issue.get("source") not in PCB_SOURCES
    ]

    for index, result in enumerate(results):
        report = dict(result.get("pcb", {}))
        board_reports.append(report)
        pcb_name = str(report.get("pcbName") or "")
        pcb_uuid = str(report.get("pcbUuid") or "")
        scope = pcb_fingerprint_scope(report, index)
        for issue in result.get("issues", []):
            if issue.get("source") not in PCB_SOURCES:
                continue
            copied = dict(issue)
            copied["pcbIndex"] = index
            copied["pcbName"] = pcb_name
            copied["pcbUuid"] = pcb_uuid
            copied["pcbScope"] = scope
            fingerprint = str(issue.get("fingerprint") or "")
            if fingerprint and not fingerprint.startswith("pcb="):
                copied["baseFingerprint"] = fingerprint
                copied["fingerprint"] = (
                    f"pcb={scope}|{fingerprint}"
                )
            merged_issues.append(copied)

    aggregate = dict(board_reports[0]) if board_reports else {}
    for field in SUM_FIELDS:
        aggregate[field] = sum(
            int(report.get(field, 0) or 0)
            for report in board_reports
        )
    aggregate["pcbTotal"] = len(board_reports)
    aggregate["pcbIndex"] = None
    aggregate["boards"] = board_reports
    aggregate["boardEdgeCheckSkipped"] = any(
        bool(report.get("boardEdgeCheckSkipped"))
        for report in board_reports
    )
    aggregate["boardEdgeSkipReason"] = "；".join(sorted({
        str(report.get("boardEdgeSkipReason", ""))
        for report in board_reports
        if report.get("boardEdgeSkipReason")
    }))

    summary = dict(base.get("summary", {}))
    summary["issues"] = len(merged_issues)
    summary["pcbDiagnostics"] = aggregate.get("diagnostics", 0)

    ignored_by_rules = []
    ignored_by_design = []
    for result in results:
        ignored_by_rules.extend(result.get("ignoredByRuleConfig", []))
        ignored_by_design.extend(result.get("ignoredDiagnostics", []))

    base["summary"] = summary
    base["issues"] = merged_issues
    base["ignoredByRuleConfig"] = ignored_by_rules
    base["ignoredDiagnostics"] = ignored_by_design
    base["pcb"] = aggregate
    base["pcbBoards"] = board_reports
    base["mode"] = "detect-all"
    return base


def _cli_helper_module():
    scripts_dir = str(ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import eprj3_mutation_runner
    return eprj3_mutation_runner


def resolve_headless_project_path(project):
    normalized = normalize_project_path(project)
    path = Path(normalized)
    if path.is_dir():
        candidates = sorted(path.glob("*.eprj3"))
        if len(candidates) == 1:
            return str(candidates[0])
    return normalized


def open_headless_session(cli_path, project, timeout=None):
    helper = _cli_helper_module()
    if timeout is None:
        timeout = max(
            60,
            min(subprocess_timeout_seconds(), 180),
        )
    project_path = resolve_headless_project_path(project)
    opened = helper.run_windows_cli(
        cli_path,
        [
            "open",
            "--path",
            helper.to_windows_path(project_path),
            "--headless",
        ],
        timeout=timeout,
    )
    value = opened.get("value")
    session_id = (
        str(value.get("sessionId") or "")
        if isinstance(value, dict)
        else ""
    )
    if not session_id:
        raise RuntimeError(
            "EDA open --headless returned no sessionId: "
            + json.dumps(opened, ensure_ascii=False)
        )
    return session_id


def project_needs_windows_copy(project):
    helper = _cli_helper_module()
    resolved = resolve_headless_project_path(project)
    windows_path = helper.to_windows_path(resolved)
    normalized = windows_path.replace("/", "\\").lower()
    return (
        windows_path.startswith("/")
        or normalized.startswith("\\\\wsl.localhost\\")
        or normalized.startswith("\\\\wsl$\\")
    )


def prepare_windows_project_copy(project):
    helper = _cli_helper_module()
    source = Path(resolve_headless_project_path(project))
    work_root = helper.default_work_root()
    work_root.mkdir(parents=True, exist_ok=True)
    temporary_root = Path(
        tempfile.mkdtemp(
            prefix="eda-fixer-detect-",
            dir=str(work_root),
        )
    )
    try:
        if source.is_file() and source.suffix.lower() == ".epro2":
            archive_layout = helper.resolve_project_layout(
                str(source),
                "",
                "",
            )
            converted = helper.convert_epro2_to_eprj3(
                archive_layout,
                temporary_root,
                "converted-project",
            )
            return str(converted.index_path), str(temporary_root)
        if source.is_dir():
            target = temporary_root / source.name
            shutil.copytree(source, target)
            return str(target), str(temporary_root)
        if source.suffix.lower() == ".eprj3":
            source_root = source.parent
            target_root = temporary_root / source_root.name
            shutil.copytree(source_root, target_root)
            target_index = target_root / source.name
            if not target_index.is_file():
                target_index = Path(
                    resolve_headless_project_path(str(target_root))
                )
            return str(target_index), str(temporary_root)
        target = temporary_root / source.name
        shutil.copy2(source, target)
        return str(target), str(temporary_root)
    except Exception:
        shutil.rmtree(temporary_root, ignore_errors=True)
        raise


def close_headless_session(cli_path, session_id):
    helper = _cli_helper_module()
    return helper.run_windows_cli(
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--schematic", default="")
    parser.add_argument("--page", default="")
    parser.add_argument("--skip-drc", action="store_true")
    parser.add_argument("--cli", default="")
    parser.add_argument(
        "--stream-progress",
        action="store_true",
        help="Stream context/detect stderr progress to the terminal",
    )
    parser.add_argument("--context-bin", default="")
    parser.add_argument("--detect-bin", default="")
    parser.add_argument("--session", default="")
    parser.add_argument("--project-id", default="")
    parser.add_argument("--schematic-name", default="")
    parser.add_argument("--page-name", default="")
    args = parser.parse_args()

    context_bin = (
        Path(args.context_bin).expanduser().resolve()
        if args.context_bin
        else CONTEXT_BIN
    )
    detect_bin = (
        Path(args.detect_bin).expanduser().resolve()
        if args.detect_bin
        else DETECT_BIN
    )
    pinned_context = bool(
        args.session
        and args.project_id
        and args.schematic_name
        and args.page_name
    )
    existing_session_id = os.environ.get(
        "EDA_FIXER_SESSION_ID", ""
    ).strip()
    owned_session_id = ""
    cli_path = args.cli
    execution_project = args.project
    temporary_project_root = ""
    cleanup_error = None
    merged = None

    try:
        if not pinned_context and not existing_session_id:
            helper = _cli_helper_module()
            cli_path = helper.discover_eda_cli(args.cli)
            print(
                "[detect-all] 创建临时 headless 会话...",
                file=sys.stderr,
                flush=True,
            )
            open_project = resolve_headless_project_path(
                args.project
            )
            is_epro2 = (
                Path(open_project).suffix.lower() == ".epro2"
            )
            if is_epro2 or project_needs_windows_copy(open_project):
                execution_project, temporary_project_root = (
                    prepare_windows_project_copy(open_project)
                )
                action = (
                    "EPRO2 工程已转换为临时 EPROJ3"
                    if is_epro2
                    else "WSL 工程已复制到 Windows 临时目录"
                )
                print(
                    "[detect-all] " + action + ": "
                    + execution_project,
                    file=sys.stderr,
                    flush=True,
                )
            owned_session_id = open_headless_session(
                cli_path,
                execution_project,
            )
            print(
                "[detect-all] 临时 headless 会话已就绪: "
                + owned_session_id,
                file=sys.stderr,
                flush=True,
            )

        if pinned_context:
            context = {
                "sessionId": args.session,
                "projectId": args.project_id,
                "schematicName": args.schematic_name,
                "pageName": args.page_name,
            }
        else:
            context_command = [
                str(context_bin),
                "--project",
                execution_project,
            ]
            if args.schematic:
                context_command += ["--schematic", args.schematic]
            if args.page:
                context_command += ["--page", args.page]
            if cli_path:
                context_command += ["--cli", cli_path]

            context_env = os.environ.copy()
            if owned_session_id:
                context_env["EDA_CLI"] = cli_path
                context_env["EDA_FIXER_SESSION_ID"] = owned_session_id
            context = run_json(
                context_command,
                stream_stderr=args.stream_progress,
                env=context_env,
            )
            if owned_session_id:
                actual_session = str(
                    context.get("sessionId") or ""
                )
                if actual_session != owned_session_id:
                    raise RuntimeError(
                        "context escaped the owned headless session: "
                        + actual_session
                    )

        detect_command = [
            str(detect_bin),
            "--session",
            context["sessionId"],
            "--project-id",
            context["projectId"],
            "--schematic",
            context["schematicName"],
            "--page",
            context["pageName"],
        ]
        if args.skip_drc:
            detect_command.append("--skip-drc")
        if cli_path:
            detect_command += ["--cli", cli_path]

        print(
            "[detect-all] 正在检测第 1 块 PCB...",
            file=sys.stderr,
            flush=True,
        )
        first = run_json(
            detect_command + ["--pcb-index", "0"],
            stream_stderr=args.stream_progress,
        )
        total = int(
            first.get("pcb", {}).get("pcbTotal", 0) or 0
        )
        results = [first]
        print(
            f"[detect-all] 第 1 块 PCB 完成，共 {total} 块",
            file=sys.stderr,
            flush=True,
        )
        for index in range(1, total):
            print(
                f"[detect-all] 正在检测第 {index + 1}/{total} "
                "块 PCB...",
                file=sys.stderr,
                flush=True,
            )
            results.append(
                run_json(
                    detect_command
                    + ["--pcb-index", str(index)],
                    stream_stderr=args.stream_progress,
                )
            )
            print(
                f"[detect-all] 第 {index + 1}/{total} 块 PCB 完成",
                file=sys.stderr,
                flush=True,
            )

        print(
            "[detect-all] 正在合并检测结果...",
            file=sys.stderr,
            flush=True,
        )
        merged = merge_detections(results)
        merged = enrich_pcb_orphan_metadata(
            merged,
            args.project,
        )
        merged = enrich_project_designators(
            merged,
            args.project,
        )
    finally:
        if owned_session_id:
            print(
                "[detect-all] 关闭临时 headless 会话: "
                + owned_session_id,
                file=sys.stderr,
                flush=True,
            )
            try:
                close_headless_session(
                    cli_path,
                    owned_session_id,
                )
            except Exception as error:
                cleanup_error = error
                print(
                    "[detect-all] 关闭临时 headless 会话失败: "
                    + str(error),
                    file=sys.stderr,
                    flush=True,
                )

        if temporary_project_root:
            print(
                "[detect-all] 清理 Windows 临时工程副本...",
                file=sys.stderr,
                flush=True,
            )
            try:
                shutil.rmtree(temporary_project_root)
            except Exception as error:
                cleanup_error = cleanup_error or error
                print(
                    "[detect-all] 清理临时工程副本失败: "
                    + str(error),
                    file=sys.stderr,
                    flush=True,
                )

    if cleanup_error is not None:
        raise cleanup_error
    print(json.dumps(
        merged,
        ensure_ascii=False,
        indent=2,
    ))

if __name__ == "__main__":
    main()
