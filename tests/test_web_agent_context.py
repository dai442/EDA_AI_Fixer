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

print("web agent context tests passed")
