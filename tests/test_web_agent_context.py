#!/usr/bin/env python3
import importlib.util
import json
import tempfile
from pathlib import Path


root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "eda_fixer_web_server", root / "web" / "server.py"
)
server = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(server)


with tempfile.TemporaryDirectory() as temporary:
    runs_root = Path(temporary)
    detect = {
        "ok": True,
        "summary": {"components": 1, "issues": 2},
        "components": [
            {
                "designator": "U4",
                "primitiveId": "e12560",
                "componentName": "ESP32",
                "properties": {"Designator": "U4"},
                "pins": [
                    {
                        "pinId": "e12560-e139",
                        "pinNumber": "15",
                        "pinType": "IN",
                        "noConnected": False,
                    }
                ],
            }
        ],
        "issues": [
            {
                "issueId": "issue-1",
                "code": "PIN_NO_NET_NO_NC",
                "designator": "U4",
                "fingerprint": "focus",
                "primitiveIds": ["e12560-e139"],
            },
            {
                "issueId": "issue-2",
                "code": "FLOATING_PIN",
                "designator": "U4",
                "fingerprint": "related",
                "primitiveIds": ["e12560-e139"],
            },
        ],
        "planActions": [{"issueId": "检测-1"}],
    }

    token = server.cache_detect_context(
        detect,
        "/tmp/demo.epro2",
        "Main",
        "Sheet_1",
        str(runs_root),
    )
    cache_dir = runs_root / ".detect-cache"
    detect_file = cache_dir / f"{token}.detect.json"
    context_file = cache_dir / f"{token}.context.json"
    assert detect_file.is_file()
    assert context_file.is_file()
    cached_detect = json.loads(detect_file.read_text(encoding="utf-8"))
    assert "planActions" not in cached_detect

    issue_path = runs_root / "focus.json"
    issue_path.write_text(
        json.dumps(detect["issues"][0], ensure_ascii=False),
        encoding="utf-8",
    )
    packed_path, meta = server.build_agent_context_file(
        {"agentContextToken": token},
        issue_path,
        str(runs_root),
    )
    assert packed_path is not None, meta
    try:
        pack = json.loads(packed_path.read_text(encoding="utf-8"))
        assert meta["used"] is True
        assert meta["source"] == "detect-only"
        assert pack["schemaVersion"] == "agent-context-v1"
        assert pack["focusIssue"]["fingerprint"] == "focus"
        assert pack["componentContext"]["designator"] == "U4"
        assert len(pack["relatedIssues"]) == 1
        assert pack["relatedIssues"][0]["issueId"] == "issue-2"
    finally:
        packed_path.unlink(missing_ok=True)

    record_id = server.save_decide_suggestion(
        detect["issues"][0],
        {
            "model": "deepseek-flash",
            "durationMs": 123,
            "decision": {
                "issueCode": "PIN_NO_NET_NO_NC",
                "recommendedCandidateId": "A",
                "riskRanking": ["A"],
                "candidates": [
                    {
                        "candidateId": "A",
                        "action": "manual_review",
                        "riskLevel": "low",
                        "confidence": "high",
                        "reason": "test",
                        "impact": "test",
                    }
                ],
            },
        },
        str(runs_root),
    )
    assert record_id
    suggestions = list(
        (runs_root / "ai-decisions").glob("*.json")
    )
    assert len(suggestions) == 1
    saved = json.loads(suggestions[0].read_text(encoding="utf-8"))
    assert saved["status"] == "suggested"
    assert saved["executionPerformed"] is False
    assert saved["decision"]["recommendedCandidateId"] == "A"

    plan_result = server.run_agent_plan(
        {"agentContextToken": token},
        str(runs_root),
    )
    assert plan_result["ok"] is True, plan_result
    plan = plan_result["data"]
    assert plan["schemaVersion"] == "agent-plan-v1"
    assert plan["mode"] == "read-only"
    assert plan["executionAllowed"] is False
    assert plan["summary"]["issueCount"] == 2
    assert plan["summary"]["withAiDecision"] == 1
    assert plan["summary"]["missingAiDecision"] == 1
    missing_issues = server.collect_missing_plan_issues(
        plan, detect
    )
    assert len(missing_issues) == 1
    assert missing_issues[0][0] == "related"

    filtered_plan_result = server.run_agent_plan(
        {
            "agentContextToken": token,
            "issueSelectors": [{"fingerprint": "focus"}],
        },
        str(runs_root),
    )
    assert filtered_plan_result["ok"] is True, filtered_plan_result
    filtered_plan = filtered_plan_result["data"]
    assert filtered_plan["filtered"] is True
    assert filtered_plan["summary"]["issueCount"] == 1
    assert filtered_plan["summary"]["withAiDecision"] == 1
    assert filtered_plan["summary"]["missingAiDecision"] == 0

    fake_run = runs_root / "12345-fake"
    fake_run.mkdir()
    (fake_run / "run-state.json").write_text(
        json.dumps({"runId": fake_run.name, "status": "rolled_back"}),
        encoding="utf-8",
    )
    assert server.resolve_agent_run_dir(
        "latest", str(runs_root)
    ) == fake_run
    assert server.resolve_agent_run_dir(
        fake_run.name, str(runs_root)
    ) == fake_run


    fake_script = runs_root / "fake_agent_orchestrator.py"
    fake_script_content = "\n".join([
        "import json",
        "import sys",
        "from pathlib import Path",
        "args = sys.argv[1:]",
        "def arg(name):",
        "    index = args.index(name)",
        "    return args[index + 1] if index + 1 < len(args) else ''",
        "detect = json.loads(Path(arg('--detect-file')).read_text(encoding='utf-8'))",
        "context = json.loads(Path(arg('--context-file')).read_text(encoding='utf-8'))",
        "print(json.dumps({",
        "    'schemaVersion': 'agent-run-v1',",
        "    'ok': True,",
        "    'status': 'completed',",
        "    'echo': {",
        "        'issueCount': len(detect.get('issues', [])),",
        "        'hasPlanActions': 'planActions' in detect,",
        "        'projectPath': context.get('projectPath', ''),",
        "        'modelArg': arg('--model'),",
        "        'focusArg': arg('--focus-issue-id'),",
        "    },",
        "}))",
    ])
    fake_script.write_text(fake_script_content, encoding="utf-8")

    jobs_store = server.JobStore(
        server.jobs_root_for(str(runs_root))
    )
    job_id = jobs_store.enqueue(
        "detect",
        {
            "project": "/tmp/demo.epro2",
            "schematic": "Main",
            "page": "Sheet_1",
            "projectId": "pid-1",
        },
    )
    claimed = jobs_store.claim_next("detect")
    assert claimed is not None and claimed["id"] == job_id
    jobs_store.complete(job_id, detect)

    original_script = server.AGENT_ORCHESTRATOR_SCRIPT
    server.AGENT_ORCHESTRATOR_SCRIPT = fake_script
    try:
        agent_result = server.run_studio_agent(
            {
                "jobId": job_id,
                "model": "fake-model",
                "request": "Diagnose all issues",
                "focusIssueId": "issue-1",
            },
            str(runs_root),
        )
    finally:
        server.AGENT_ORCHESTRATOR_SCRIPT = original_script

    assert agent_result["ok"] is True, agent_result
    assert agent_result["jobId"] == job_id
    assert agent_result["readOnly"] is True
    assert agent_result["executionAllowed"] is False
    echo = agent_result["agentRun"]["echo"]
    assert echo["issueCount"] == 2
    assert echo["hasPlanActions"] is False
    assert echo["projectPath"].endswith("demo.epro2")
    assert echo["modelArg"] == "fake-model"
    assert echo["focusArg"] == "issue-1"

print("web agent context tests passed")
