#!/usr/bin/env python3
import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path


root = Path(__file__).resolve().parents[1]
runner = root / "scripts" / "mutation_runner.py"
corpus_path = (
    root / "tests" / "mutations" / "control_plane_corpus.json"
)
plan_bin = Path(sys.argv[1]).resolve()
snapshot_bin = Path(sys.argv[2]).resolve()


def run_runner(output_dir, corpus=None):
    command = [
        sys.executable,
        str(runner),
        "--plan-bin",
        str(plan_bin),
        "--snapshot-bin",
        str(snapshot_bin),
        "--output-dir",
        str(output_dir),
    ]
    if corpus is not None:
        command += ["--corpus", str(corpus)]
    return subprocess.run(
        command,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        timeout=120,
    )


corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
expected_ids = [case["id"] for case in corpus["cases"]]

with tempfile.TemporaryDirectory() as temp:
    workspace = Path(temp)
    output_dir = workspace / "report"
    result = run_runner(output_dir)
    assert result.returncode == 0, (
        f"runner failed with {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )

    report_path = output_dir / "mutation-report.json"
    markdown_path = output_dir / "mutation-report.md"
    assert report_path.is_file()
    assert markdown_path.is_file()
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["schemaVersion"] == "mutation-report-v1"
    assert report["mode"] == "synthetic-control-plane"
    assert report["detectionRecall"] == "not-evaluated"
    assert report["detectorFalsePositiveRate"] == "not-evaluated"
    assert report["repairSuccess"] == "not-evaluated"

    summary = report["summary"]
    assert summary["mutationCount"] == len(expected_ids), summary
    assert summary["caught"] == len(expected_ids), summary
    assert summary["missed"] == 0, summary
    assert summary["errors"] == 0, summary
    assert summary["catchRate"] == 1.0, summary
    assert summary["cleanControlsPassed"] == 2, summary
    assert summary["cleanControlsTotal"] == 2, summary
    assert summary["rollbackChecksPassed"] == 1, summary
    assert summary["rollbackChecksTotal"] == 1, summary
    assert summary["byteIdenticalAfterRestore"] == 1, summary

    guards = report["guards"]
    assert guards["policyGate"]["total"] == 10, guards
    assert guards["policyGate"]["caught"] == 10, guards
    assert guards["agentPlanGuards"]["total"] == 6, guards
    assert guards["agentPlanGuards"]["caught"] == 6, guards
    assert guards["snapshotRollback"]["byteIdenticalAfterRestore"] == 1

    assert [case["id"] for case in report["cases"]] == expected_ids
    assert all(
        case["status"] == "caught" for case in report["cases"]
    ), report["cases"]
    assert report["survivors"] == []

    rollback = next(
        control
        for control in report["cleanControls"]
        if control["type"] == "snapshot_rollback"
    )
    assert rollback["status"] == "passed", rollback
    assert rollback["evidence"]["baselineIdentical"] is True
    assert rollback["evidence"]["mutatedIdentical"] is False
    assert rollback["evidence"]["restoredIdentical"] is True
    assert rollback["evidence"]["byteIdenticalAfterRestore"] is True
    assert rollback["evidence"]["rescuePreserved"] is True

    markdown = markdown_path.read_text(encoding="utf-8")
    assert "EDA AI Fixer" in markdown
    assert "## Survivors" in markdown
    assert "## 范围限制" in markdown
    assert "unknown_issue_fails_closed" in markdown

    # Negative control: corrupt one expected outcome and prove the runner
    # reports a survivor and exits nonzero instead of always passing.
    broken_corpus = copy.deepcopy(corpus)
    target_id = "floating_pin_requires_human_approval"
    target = next(
        case
        for case in broken_corpus["cases"]
        if case["id"] == target_id
    )
    target["check"] = {"kind": "policy_block"}
    broken_path = workspace / "broken-corpus.json"
    broken_path.write_text(
        json.dumps(broken_corpus, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    broken_output = workspace / "broken-report"
    broken_result = run_runner(broken_output, broken_path)
    assert broken_result.returncode == 1, (
        "runner should fail when an expected guard outcome is missed\n"
        f"stdout:\n{broken_result.stdout}\n"
        f"stderr:\n{broken_result.stderr}"
    )
    broken_report = json.loads(
        (broken_output / "mutation-report.json").read_text(
            encoding="utf-8"
        )
    )
    broken_target = next(
        case
        for case in broken_report["cases"]
        if case["id"] == target_id
    )
    assert broken_target["status"] == "missed", broken_target
    assert any(
        survivor["id"] == target_id
        for survivor in broken_report["survivors"]
    )
    assert broken_report["summary"]["missed"] == 1
    assert broken_report["summary"]["caught"] == len(expected_ids) - 1

print("mutation runner tests passed")
