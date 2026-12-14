#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

propose_bin = Path(sys.argv[1])

models = {
    "models": [
        {
            "name": "alpha",
            "baseUrl": "https://alpha.example/v1",
            "model": "alpha-chat",
            "apiKeyEnv": "ALPHA_API_KEY",
        },
        {
            "name": "beta",
            "baseUrl": "http://127.0.0.1:8000/v1",
            "model": "beta-chat",
            "apiKeyEnv": "BETA_API_KEY",
        },
    ]
}

with tempfile.TemporaryDirectory() as temp:
    config = Path(temp) / "models.json"
    config.write_text(json.dumps(models), encoding="utf-8")
    env = os.environ.copy()
    env["EDA_MODELS_FILE"] = str(config)
    result = subprocess.run(
        [str(propose_bin), "--list-models"],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    payload = json.loads(result.stdout)
    assert [item["name"] for item in payload["models"]] == ["alpha", "beta"]
    assert payload["models"][0]["apiKeyEnv"] == "ALPHA_API_KEY"

print("llm model config tests passed")
