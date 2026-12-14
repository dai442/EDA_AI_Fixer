#!/usr/bin/env python3
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTEXT_BIN = ROOT / "build" / "context"
DETECT_BIN = ROOT / "build" / "detect"

PCB_SOURCES = {"pcb", "pcb-dfm", "pcb-cross-stage"}
SUM_FIELDS = {
    "viaCount", "analyzedViaPairs", "skippedBlindViaPairs",
    "trackCount", "padCount", "unsupportedPadCount",
    "pourCount", "pouredCount", "unmappedPouredCount",
    "pouredCopperSurfaceCount", "pouredEdgeCheckSkipped",
    "boardOutlineCount", "boardEdgeDiagnostics",
    "planeDiagnostics", "dfmDiagnostics", "thinTraceCount",
    "viaInPadCount", "powerTraceTooNarrowCount",
    "pcbDecouplingTooFarCount", "blindViaCount",
    "crossStageDiagnostics", "diagnostics", "diffPairDiagnostics",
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


def run_json(command, timeout=300):
    result = subprocess.run(
        [str(part) for part in command],
        cwd=str(ROOT),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    payload = parse_json_output(result.stdout)
    if result.returncode != 0 or not isinstance(payload, dict):
        raise RuntimeError(
            f"command failed: {' '.join(str(part) for part in command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return payload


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
        pcb_name = report.get("pcbName", "")
        for issue in result.get("issues", []):
            if issue.get("source") not in PCB_SOURCES:
                continue
            copied = dict(issue)
            copied["pcbIndex"] = index
            copied["pcbName"] = pcb_name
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--schematic", default="")
    parser.add_argument("--page", default="")
    parser.add_argument("--skip-drc", action="store_true")
    parser.add_argument("--cli", default="")
    args = parser.parse_args()

    context_command = [CONTEXT_BIN, "--project", args.project]
    if args.schematic:
        context_command += ["--schematic", args.schematic]
    if args.page:
        context_command += ["--page", args.page]
    context = run_json(context_command, timeout=180)

    detect_command = [
        DETECT_BIN,
        "--session", context["sessionId"],
        "--project-id", context["projectId"],
        "--schematic", context["schematicName"],
        "--page", context["pageName"],
    ]
    if args.skip_drc:
        detect_command.append("--skip-drc")
    if args.cli:
        detect_command += ["--cli", args.cli]

    print("[detect-all] 正在检测第 1 块 PCB...", file=sys.stderr, flush=True)
    first = run_json(detect_command + ["--pcb-index", "0"], timeout=300)
    total = int(first.get("pcb", {}).get("pcbTotal", 0) or 0)
    results = [first]
    print(
        f"[detect-all] 第 1 块 PCB 完成，共 {total} 块",
        file=sys.stderr,
        flush=True,
    )
    for index in range(1, total):
        print(
            f"[detect-all] 正在检测第 {index + 1}/{total} 块 PCB...",
            file=sys.stderr,
            flush=True,
        )
        results.append(run_json(
            detect_command + ["--pcb-index", str(index)],
            timeout=300,
        ))
        print(
            f"[detect-all] 第 {index + 1}/{total} 块 PCB 完成",
            file=sys.stderr,
            flush=True,
        )

    print("[detect-all] 正在合并检测结果...", file=sys.stderr, flush=True)

    print(json.dumps(
        merge_detections(results),
        ensure_ascii=False,
        indent=2,
    ))


if __name__ == "__main__":
    main()
