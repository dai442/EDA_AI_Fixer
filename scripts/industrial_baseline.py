#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import select
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SAFE_ID = re.compile(r"^[A-Za-z0-9._-]+$")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_manifest(path: Path) -> list[dict[str, Any]]:
    data = read_json(path)
    if not isinstance(data, dict) or data.get("schemaVersion") != 1:
        raise ValueError("manifest must contain schemaVersion=1")
    projects = data.get("projects")
    if not isinstance(projects, list):
        raise ValueError("manifest.projects must be a list")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(projects, 1):
        if not isinstance(item, dict):
            raise ValueError(f"project #{index} must be an object")
        project_id = str(item.get("id") or "").strip()
        project_path = str(item.get("project") or "").strip()
        if not project_id or not SAFE_ID.match(project_id):
            raise ValueError(f"project #{index} has invalid id")
        if not project_path:
            raise ValueError(f"project #{index} is missing project path")
        if project_id in seen:
            raise ValueError(f"duplicate project id: {project_id}")
        seen.add(project_id)
        categories = item.get("category") or []
        if not isinstance(categories, list):
            raise ValueError(f"project #{index} category must be a list")
        result.append({
            "id": project_id,
            "project": project_path,
            "category": [str(value) for value in categories],
            "notes": str(item.get("notes") or ""),
        })
    return result


def project_results_dir(results_root: Path, project_id: str) -> Path:
    if not SAFE_ID.match(project_id):
        raise ValueError(f"invalid project id: {project_id}")
    return results_root / "projects" / project_id


def collect_project(entry: dict[str, Any], results_root: Path) -> dict[str, Any]:
    project_dir = project_results_dir(results_root, entry["id"])
    report_path = project_dir / "safety-reference-report.json"
    if not report_path.is_file():
        return {
            "id": entry["id"],
            "project": entry["project"],
            "category": entry["category"],
            "status": "pending",
            "reason": "safety-reference-report.json not found",
            "metrics": None,
        }
    try:
        report = read_json(report_path)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        return {
            "id": entry["id"],
            "project": entry["project"],
            "category": entry["category"],
            "status": "error",
            "reason": f"invalid safety report: {error}",
            "metrics": None,
        }
    if not isinstance(report, dict):
        return {
            "id": entry["id"],
            "project": entry["project"],
            "category": entry["category"],
            "status": "error",
            "reason": "safety report root is not an object",
            "metrics": None,
        }
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    modes = report.get("modes") if isinstance(report.get("modes"), dict) else {}
    mode_metrics: dict[str, Any] = {}
    for mode in ("projected", "same-layer"):
        mode_data = modes.get(mode)
        observed = (
            mode_data.get("observed", {})
            if isinstance(mode_data, dict) and isinstance(mode_data.get("observed"), dict)
            else {}
        )
        mode_metrics[mode] = {
            "passed": bool(mode_data.get("passed")) if isinstance(mode_data, dict) else None,
            "violatingPairs": observed.get("violatingPairs"),
            "overlappingPairs": observed.get("overlappingPairs"),
            "layerSkippedPairs": observed.get("layerSkippedPairs"),
            "diagnostics": observed.get("diagnostics"),
            "unsupportedObjects": observed.get("unsupportedObjects"),
        }
    return {
        "id": entry["id"],
        "project": entry["project"],
        "category": entry["category"],
        "status": "measured",
        "reason": "",
        "metrics": {
            "passed": bool(summary.get("passed")),
            "sourceUnchanged": bool(summary.get("sourceUnchanged")),
            "sessionClosed": bool(summary.get("sessionClosed")),
            "visualEvidenceCaptured": summary.get("visualEvidenceCaptured"),
            "modes": mode_metrics,
        },
    }


def run_project(
    entry: dict[str, Any],
    results_root: Path,
    timeout: int,
    visual_evidence: bool,
) -> dict[str, Any]:
    project_path = Path(entry["project"]).expanduser()
    if not project_path.exists():
        return {
            "id": entry["id"],
            "project": entry["project"],
            "category": entry["category"],
            "status": "error",
            "reason": "project path does not exist",
            "metrics": None,
        }
    output_dir = project_results_dir(results_root, entry["id"])
    output_dir.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        str(ROOT / "scripts" / "safety_reference_runner.py"),
        str(project_path),
        "--output-dir",
        str(output_dir),
        "--timeout",
        str(timeout),
    ]
    if visual_evidence:
        command.append("--visual-evidence")
    print(f"[baseline] running {entry['id']} ...", flush=True)
    process = subprocess.Popen(
        command,
        cwd=str(ROOT),
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    collected_lines: list[str] = []
    deadline = time.monotonic() + max(120, timeout + 300)
    try:
        assert process.stdout is not None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                process.kill()
                process.wait()
                return {
                    "id": entry["id"],
                    "project": entry["project"],
                    "category": entry["category"],
                    "status": "error",
                    "reason": "safety reference runner timed out",
                    "metrics": None,
                }
            ready, _, _ = select.select(
                [process.stdout], [], [], min(1.0, remaining)
            )
            if ready:
                line = process.stdout.readline()
                if line:
                    collected_lines.append(line)
                    print(line, end="", flush=True)
                    continue
                if process.poll() is not None:
                    break
                time.sleep(0.05)
                continue
            if process.poll() is not None:
                break
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()

    detail = "".join(collected_lines).strip()[-1200:]
    if process.returncode != 0:
        return {
            "id": entry["id"],
            "project": entry["project"],
            "category": entry["category"],
            "status": "error",
            "reason": f"safety reference runner failed: {detail}",
            "metrics": None,
        }
    print(f"[baseline] finished {entry['id']}", flush=True)
    return collect_project(entry, results_root)


def build_summary(
    manifest_path: Path,
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    measured = [item for item in results if item.get("status") == "measured"]
    metrics = [item["metrics"] for item in measured]
    aggregate = None
    if metrics:
        aggregate = {
            "measuredProjects": len(metrics),
            "allPassed": all(bool(item.get("passed")) for item in metrics),
            "sourceUnchangedAll": all(bool(item.get("sourceUnchanged")) for item in metrics),
            "sessionClosedAll": all(bool(item.get("sessionClosed")) for item in metrics),
        }
    return {
        "schemaVersion": 1,
        "generatedAtUnix": int(time.time()),
        "manifest": str(manifest_path),
        "projectCount": len(results),
        "measuredCount": len(measured),
        "pendingCount": sum(1 for item in results if item.get("status") == "pending"),
        "errorCount": sum(1 for item in results if item.get("status") == "error"),
        "metricsAggregate": aggregate,
        "results": results,
    }


def render_markdown(summary: dict[str, Any]) -> str:
    lines = [
        "# Industrial Validation Baseline",
        "",
        f"- Manifest: `{summary.get('manifest', 'redacted')}`",
        f"- Projects: {summary['projectCount']}",
        f"- Measured: {summary['measuredCount']}",
        f"- Pending: {summary['pendingCount']}",
        f"- Errors: {summary['errorCount']}",
        "",
    ]
    if summary["metricsAggregate"] is None:
        lines.append("No measured projects yet. No metrics were inferred.")
    else:
        aggregate = summary["metricsAggregate"]
        lines.extend([
            f"- All passed: {aggregate['allPassed']}",
            f"- Source unchanged: {aggregate['sourceUnchangedAll']}",
            f"- Session closed: {aggregate['sessionClosedAll']}",
        ])
    lines.extend([
        "",
        "| Project | Status | Passed | Source Unchanged | Session Closed |",
        "| --- | --- | --- | --- | --- |",
    ])
    for item in summary["results"]:
        metrics = item.get("metrics") or {}
        passed = "—" if item["status"] != "measured" else str(bool(metrics.get("passed")))
        source = "—" if item["status"] != "measured" else str(bool(metrics.get("sourceUnchanged")))
        closed = "—" if item["status"] != "measured" else str(bool(metrics.get("sessionClosed")))
        lines.append(
            f"| `{item['id']}` | {item['status']} | {passed} | {source} | {closed} |"
        )
    lines.append("")
    return "\n".join(lines)


def write_outputs(
    manifest_path: Path,
    results: list[dict[str, Any]],
    output_dir: Path,
) -> dict[str, Any]:
    summary = build_summary(manifest_path, results)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "baseline.json"
    md_path = output_dir / "baseline.md"
    json_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_markdown(summary), encoding="utf-8")
    return {
        "summary": summary,
        "jsonPath": str(json_path),
        "markdownPath": str(md_path),
    }


def sanitize_summary(summary: dict[str, Any]) -> dict[str, Any]:
    sanitized_results = []
    for item in summary.get("results", []):
        entry = dict(item)
        entry.pop("project", None)
        sanitized_results.append(entry)
    return {
        "schemaVersion": summary.get("schemaVersion", 1),
        "generatedAtUnix": summary.get("generatedAtUnix"),
        "projectCount": summary.get("projectCount", 0),
        "measuredCount": summary.get("measuredCount", 0),
        "pendingCount": summary.get("pendingCount", 0),
        "errorCount": summary.get("errorCount", 0),
        "pathRedacted": True,
        "scopeNote": (
            "Sanitized measured-run summary. Project paths are removed; "
            "projectCount is measured entries, not necessarily independent boards."
        ),
        "metricsAggregate": summary.get("metricsAggregate"),
        "results": sanitized_results,
    }


def write_snapshot(
    manifest_path: Path,
    results: list[dict[str, Any]],
    snapshot_dir: Path,
) -> dict[str, Any]:
    summary = build_summary(manifest_path, results)
    sanitized = sanitize_summary(summary)
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    json_path = snapshot_dir / "industrial-baseline.json"
    md_path = snapshot_dir / "industrial-baseline.md"
    json_path.write_text(
        json.dumps(sanitized, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_markdown(sanitized), encoding="utf-8")
    return {
        "summary": sanitized,
        "jsonPath": str(json_path),
        "markdownPath": str(md_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Collect industrial validation baseline from real run reports."
    )
    parser.add_argument(
        "--manifest",
        default=str(ROOT / "validation" / "projects.local.json"),
    )
    parser.add_argument(
        "--results-root",
        default=str(ROOT / "build" / "industrial-baseline"),
    )
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--snapshot-dir", default="")
    parser.add_argument("--project-id", default="")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--visual-evidence", action="store_true")
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()

    manifest_path = Path(args.manifest).expanduser().resolve()
    results_root = Path(args.results_root).expanduser().resolve()
    output_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else results_root
    )
    entries = load_manifest(manifest_path)
    if args.project_id:
        entries = [entry for entry in entries if entry["id"] == args.project_id]
        if not entries:
            raise SystemExit(f"project id not found in manifest: {args.project_id}")

    results = []
    for entry in entries:
        if args.run:
            results.append(
                run_project(
                    entry,
                    results_root,
                    args.timeout,
                    args.visual_evidence,
                )
            )
        else:
            results.append(collect_project(entry, results_root))

    output = write_outputs(manifest_path, results, output_dir)
    if args.snapshot_dir:
        snapshot = write_snapshot(
            manifest_path,
            results,
            Path(args.snapshot_dir).expanduser().resolve(),
        )
        output["snapshotJsonPath"] = snapshot["jsonPath"]
        output["snapshotMarkdownPath"] = snapshot["markdownPath"]
    print(json.dumps(output["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
