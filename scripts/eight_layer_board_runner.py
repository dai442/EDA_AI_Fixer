#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import eprj3_mutation_runner as runner  # noqa: E402
import eight_layer_stackup as stackup  # noqa: E402
import safety_reference_runner as reference  # noqa: E402


SCHEMA_VERSION = 1


def log(message: str) -> None:
    print(f"[eight-layer] {message}", file=sys.stderr, flush=True)


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Copy a project, convert its PCB documents to an 8-layer "
            "stackup, inject deterministic layer test geometry and verify "
            "projected/same-layer detection."
        )
    )
    parser.add_argument(
        "project_path",
        help=".eprj3 folder/index or .epro2 archive",
    )
    parser.add_argument("--schematic", default="")
    parser.add_argument("--page", default="")
    parser.add_argument("--cli", default="")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument(
        "--work-root",
        default="",
        help="Windows-accessible temporary directory root",
    )
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / "build" / "eight-layer-report"),
    )
    parser.add_argument(
        "--export-project",
        default=str(
            ROOT
            / "build"
            / "eight-layer-board"
            / "EDA_FIXER_8Layer"
        ),
        help=(
            "Export the saved 8-layer project to this directory. "
            "Use an empty string to skip export."
        ),
    )
    parser.add_argument("--keep-workspace", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def export_project(
    source_root: Path,
    destination: Path,
) -> str:
    if destination.exists():
        raise FileExistsError(
            f"export destination already exists: {destination}"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source_root, destination)
    index_candidates = sorted(destination.glob("*.eprj3"))
    if len(index_candidates) != 1:
        return str(destination)

    original_index = index_candidates[0]
    desired_index = destination / f"{destination.name}.eprj3"
    if original_index == desired_index:
        return str(desired_index)

    document = json.loads(
        original_index.read_text(encoding="utf-8")
    )
    if isinstance(document, dict):
        document["name"] = destination.name
    desired_index.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    original_index.unlink()
    return str(desired_index)


def run_injection(
    cli_path: str,
    session_id: str,
    run_root: Path,
    cases: dict[str, Any],
    timeout: int,
) -> dict[str, Any]:
    injection_js = run_root / "inject-eight-layer.js"
    injection_js.write_text(
        stackup.build_injection_js(cases),
        encoding="utf-8",
    )
    invoke_timeout = min(timeout, 180)
    invoked = runner.run_windows_cli(
        cli_path,
        [
            "invoke",
            "--session",
            session_id,
            "--timeout",
            str(invoke_timeout * 1000),
            "--code-file",
            runner.to_windows_path(injection_js),
        ],
        timeout=invoke_timeout + 30,
    )
    injected = invoked.get("value")
    if not isinstance(injected, dict):
        raise RuntimeError(
            "8-layer injection returned no object"
        )
    created = injected.get("created")
    expected_count = (
        len(cases["sameLayer"]) * 2
        + len(cases["crossLayer"]) * 2
    )
    if not isinstance(created, dict) or len(created) != expected_count:
        raise RuntimeError(
            f"expected {expected_count} injected objects, got {created}"
        )
    log(f"已注入 {created.__len__()} 个八层测试对象")
    return injected


def inspect_post_save_stackup(
    source_root: Path,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    pcb_dir = source_root / "pcb"
    if not pcb_dir.is_dir():
        return results
    for pcb_file in sorted(pcb_dir.glob("*.epcb2")):
        try:
            info = stackup.inspect_epcb2_stackup(pcb_file)
        except Exception as error:
            results.append({
                "path": str(pcb_file),
                "error": str(error),
                "pcbDocumentCount": 0,
                "documents": [],
            })
            continue
        results.append(info)
    return results


def stackup_after_save_is_8_layer(
    post_save_files: list[dict[str, Any]],
) -> bool:
    documents = [
        document
        for file_info in post_save_files
        for document in file_info.get("documents", [])
    ]
    if not documents:
        return False
    return all(
        document.get("layerCount") == 8
        and tuple(document.get("copperOrder") or ())
        == stackup.EXPECTED_COPPER_ORDER
        for document in documents
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_arguments(argv)
    layout = runner.resolve_project_layout(
        args.project_path,
        args.schematic,
        args.page,
    )
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:8].upper()
    cases = stackup.build_cases(token)

    if args.dry_run:
        print(json.dumps({
            "mode": "dry-run",
            "project": str(layout.index_path),
            "layerCount": len(stackup.COPPER_LAYERS),
            "layers": [
                {"id": layer_id, "name": name}
                for layer_id, name, _ in stackup.COPPER_LAYERS
            ],
            "physicalStack": [
                {
                    "layerId": row["layerId"],
                    "zIndex": row["zIndex"],
                    "thickness": row["payload"]["thickness"],
                    "material": row["payload"]["material"],
                }
                for row in stackup.STACK_ROWS
            ],
            "expected":
                {
                    mode: stackup.validate_detection(
                        mode,
                        cases,
                        {
                            "pcb": {},
                            "issues": [],
                        },
                    )["summary"]["expected"]
                    for mode in ("projected", "same-layer")
                },
            "cases": {
                "sameLayer": len(cases["sameLayer"]),
                "crossLayer": len(cases["crossLayer"]),
            },
        }, ensure_ascii=False, indent=2))
        return 0

    cli_path = runner.discover_eda_cli(args.cli)
    work_parent = (
        Path(args.work_root).expanduser().resolve()
        if args.work_root
        else runner.default_work_root()
    )
    runner.ensure_safe_work_root(work_parent, layout)
    work_parent.mkdir(parents=True, exist_ok=True)
    run_root = work_parent / f"eight-layer-{token.lower()}"
    if run_root.exists():
        raise FileExistsError(run_root)

    source_before = runner.source_snapshot(layout)
    cleanup_errors: list[str] = []
    session_id = ""
    session_closed = False
    execution_layout: Any = None
    injection: dict[str, Any] = {}
    patched_files: list[dict[str, Any]] = []
    mode_results: dict[str, Any] = {}
    exported_project = ""
    post_save_stackup: list[dict[str, Any]] = []
    execution_error = ""

    try:
        log(f"准备临时工程: {layout.index_path}")
        execution_layout = reference.copy_for_reference(
            layout, run_root, token
        )
        pcb_dir = execution_layout.source_root / "pcb"
        if not pcb_dir.is_dir():
            raise RuntimeError("project has no pcb directory")
        for pcb_file in sorted(pcb_dir.glob("*.epcb2")):
            info = stackup.inspect_epcb2_stackup(pcb_file)
            if info["pcbDocumentCount"] == 0:
                continue
            patched = stackup.patch_epcb2_stackup(pcb_file)
            patched_files.append(patched)
            for document in patched["documents"]:
                log(
                    "叠层已改为 8 层: "
                    + str(document["copperOrder"])
                )
        if not patched_files:
            raise RuntimeError(
                "no PCB documents found to patch"
            )

        open_timeout = max(60, min(args.timeout, 180))
        opened = runner.run_windows_cli(
            cli_path,
            [
                "open",
                "--path",
                runner.to_windows_path(
                    execution_layout.index_path
                ),
                "--headless",
            ],
            timeout=open_timeout,
        )
        opened_value = opened.get("value")
        session_id = (
            str(opened_value.get("sessionId") or "")
            if isinstance(opened_value, dict)
            else ""
        )
        if not session_id:
            raise RuntimeError(
                "EDA open did not return a sessionId"
            )
        log(f"headless 会话已打开: {session_id}")

        reference.wait_for_pcb_document(
            cli_path,
            session_id,
            run_root,
            args.timeout,
        )
        injection = run_injection(
            cli_path,
            session_id,
            run_root,
            cases,
            args.timeout,
        )

        for mode in ("projected", "same-layer"):
            rules_path = run_root / f"rules-{mode}.json"
            rules_path.write_text(
                json.dumps(
                    stackup.rules_for_mode(mode, cases),
                    ensure_ascii=False,
                    indent=2,
                ) + "\n",
                encoding="utf-8",
            )
            detection_path = (
                output_dir / f"eight-layer-detection-{mode}.json"
            )
            detection = reference.run_detection(
                execution_layout,
                cli_path,
                session_id,
                rules_path,
                detection_path,
                args.timeout,
            )
            validation = stackup.validate_detection(
                mode, cases, detection
            )
            validation["detectionArtifact"] = str(
                detection_path
            )
            mode_results[mode] = validation
            status = "passed" if validation["passed"] else "failed"
            log(f"{mode} 检测校验: {status}")
            for failure in validation.get("failures", [])[:12]:
                log(
                    "  FAIL "
                    + str(failure.get("name"))
                    + " expected="
                    + repr(failure.get("expected"))
                    + " actual="
                    + repr(failure.get("actual"))
                )
    except Exception as error:  # noqa: BLE001
        execution_error = str(error)
        cleanup_errors.append(f"execution: {error}")
        log(f"执行失败: {error}")
    finally:
        if session_id:
            log(f"关闭 headless 会话: {session_id}")
            try:
                runner.run_windows_cli(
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
                session_closed = True
                log("headless 会话已关闭")
            except Exception as error:  # noqa: BLE001
                cleanup_errors.append(f"session close: {error}")

        if execution_layout is not None:
            post_save_stackup = inspect_post_save_stackup(
                execution_layout.source_root
            )
            if not stackup_after_save_is_8_layer(
                post_save_stackup
            ):
                cleanup_errors.append(
                    "saved project is not an 8-layer project"
                )

            if (
                args.export_project
                and executed_and_persisted(
                    injection,
                    patched_files,
                    mode_results,
                )
            ):
                try:
                    destination = Path(
                        args.export_project
                    ).expanduser().resolve()
                    exported_project = export_project(
                        execution_layout.source_root,
                        destination,
                    )
                    log(f"八层工程已导出: {exported_project}")
                except Exception as error:  # noqa: BLE001
                    cleanup_errors.append(f"export: {error}")
                    log(f"导出失败: {error}")

        if not args.keep_workspace and run_root.exists():
            log("清理临时工程副本...")
            try:
                shutil.rmtree(run_root)
                log("临时工程副本已清理")
            except OSError as error:
                cleanup_errors.append(str(error))

        source_after = runner.source_snapshot(layout)

    source_unchanged = source_before == source_after
    modes_passed = (
        set(mode_results) == {"projected", "same-layer"}
        and all(
            bool(item.get("passed"))
            for item in mode_results.values()
        )
    )
    export_requested = bool(args.export_project)
    export_passed = (
        not export_requested
        or bool(exported_project)
    )
    passed = (
        not execution_error
        and modes_passed
        and source_unchanged
        and session_closed
        and not cleanup_errors
        and export_passed
        and stackup_after_save_is_8_layer(post_save_stackup)
    )

    report = {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": time.strftime(
            "%Y-%m-%d %H:%M:%S",
            time.localtime(),
        ),
        "generatedAtUnix": int(time.time()),
        "project": {
            "kind": layout.kind,
            "sourcePath": str(layout.index_path),
            "schematicName": layout.schematic_name,
            "pageName": layout.page_name,
        },
        "reference": {
            "token": token,
            "cases": cases,
            "injection": injection,
        },
        "stackup": {
            "files": patched_files,
            "postSaveFiles": post_save_stackup,
            "postSaveIsEightLayer":
                stackup_after_save_is_8_layer(
                    post_save_stackup
                ),
        },
        "modes": mode_results,
        "exportedProject": exported_project,
        "outputDir": str(output_dir),
        "summary": {
            "passed": passed,
            "executionError": execution_error,
            "sourceUnchanged": source_unchanged,
            "sessionClosed": session_closed,
            "injectionPersisted":
                bool(injection.get("persistedToDisk")),
            "modesPassed": modes_passed,
            "exportRequested": export_requested,
            "exportedProject": exported_project,
            "cleanupErrors": cleanup_errors,
        },
        "limitations": [
            "This 8-layer board is a generated test fixture, not a certification sample.",
            "It covers 8 active copper layers and 7 dielectric layers with a 1.60mm nominal stackup.",
            "Blind and buried via span metadata is not injected by this runner.",
            "All source project files remain unchanged; the exported project is a separate copy.",
        ],
    }

    report_json_path = output_dir / "eight-layer-report.json"
    report_md_path = output_dir / "eight-layer-report.md"
    report["reportJson"] = str(report_json_path)
    report["reportMarkdown"] = str(report_md_path)

    report_json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report_md_path.write_text(
        stackup.render_markdown(report),
        encoding="utf-8",
    )

    print(json.dumps({
        "ok": passed,
        "reportJson": str(report_json_path),
        "reportMarkdown": str(report_md_path),
        "exportedProject": exported_project,
        "sourceUnchanged": source_unchanged,
        "sessionClosed": session_closed,
        "modes": {
            mode: {
                "passed": result.get("passed"),
                "observed": (
                    result.get("summary") or {}
                ).get("observed"),
                "failures": result.get("failures"),
            }
            for mode, result in mode_results.items()
        },
        "errors": cleanup_errors,
    }, ensure_ascii=False, indent=2))
    return 0 if passed else 1


def executed_and_persisted(
    injection: dict[str, Any],
    patched_files: list[dict[str, Any]],
    mode_results: dict[str, Any],
) -> bool:
    return (
        bool(injection.get("persistedToDisk"))
        and bool(patched_files)
        and bool(mode_results)
    )


if __name__ == "__main__":
    raise SystemExit(main())
