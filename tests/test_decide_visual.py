#!/usr/bin/env python3
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


decide_bin = Path(sys.argv[1])

tiny_png = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+A8AAQUBAScY42YAAAAASUVORK5CYII="
)

issue = {
    "issueId": "issue-1",
    "code": "PIN_NO_NET_NO_NC",
    "designator": "U4",
    "fingerprint": "focus",
    "primitiveIds": ["e12560-e139"],
}

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    issue_path = root / "issue.json"
    image_path = root / "crop.png"
    models_path = root / "models.json"
    issue_path.write_text(
        json.dumps(issue, ensure_ascii=False), encoding="utf-8"
    )
    image_path.write_bytes(tiny_png)
    models_path.write_text(
        json.dumps(
            {
                "models": [
                    {
                        "name": "mock",
                        "baseUrl": "http://127.0.0.1:1",
                        "model": "mock-model",
                        "apiKeyEnv": "MOCK_API_KEY",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["EDA_MODELS_FILE"] = str(models_path)
    env.pop("MOCK_API_KEY", None)

    result = subprocess.run(
        [
            str(decide_bin),
            "--issue-file",
            str(issue_path),
            "--image-file",
            str(image_path),
            "--visual-review",
            "--dry-run-request",
        ],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    payload = json.loads(result.stdout)
    assert payload["mode"] == "visual-review-dry-run"
    assert payload["imageBytes"] == len(tiny_png)

    request = payload["request"]
    assert request["model"] == "mock-model"
    tool = request["tools"][0]["function"]
    assert tool["name"] == "review_visual_evidence"
    verdict_schema = tool["parameters"]["properties"]["verdict"]
    assert set(verdict_schema["enum"]) == {
        "supports",
        "contradicts",
        "uncertain",
    }

    content = request["messages"][1]["content"]
    assert content[0]["type"] == "text"
    text_payload = json.loads(content[0]["text"])
    assert text_payload["policy"]["visualOnly"] is True
    assert text_payload["policy"]["readOnly"] is True
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith(
        "data:image/png;base64,"
    )

print("decide visual review tests passed")
