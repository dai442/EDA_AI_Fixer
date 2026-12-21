#!/usr/bin/env python3
import base64
import importlib.util
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
STUDIO = (ROOT / "web" / "studio.html").read_text(encoding="utf-8")
SERVER = (ROOT / "web" / "server.py").read_text(encoding="utf-8")
INDEX = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
README = (ROOT / "README.md").read_text(encoding="utf-8")
DROP = (ROOT / "web" / "studio_drop.py").read_text(
    encoding="utf-8"
)
START_SCRIPT = (ROOT / "web" / "start.sh").read_text(
    encoding="utf-8"
)


for marker in (
    'request("/api/detect/jobs"',
    'request("/api/detect/jobs/cancel"',
    "waitForDetectJob",
    "updateProgressFromJob",
    "resumeSavedDetection",
    "progressFill",
    "cancelDetectButton",
    "sessionStorage",
    "encodeURIComponent(jobId)",
    'method: "POST"',
    'credentials: "same-origin"',
    "X-EDA-CSRF-Token",
    "eda-csrf-token",
    "window.studioBridge",
    "getPathForFile",
    "isAbsoluteProjectPath",
    "draggedProjectRequest",
    "/api/studio/resolve-drop",
    'initial.get("autostart") === "1"',
    "selectedBoardIndex",
    "function issueBoardIndex",
    'data-board-index="${boardIndex === null ? "all" : boardIndex}"',
    "全部电路板",
    "禁止自动放行",
    "非认证签核",
    "二维铜边筛查",
    "最危险对象对",
    "展开完整检测证据（原始数据）",
    "不调用云端模型",
    "issueBoardName(issue, boards)",
    'request("/api/studio-evidence"',
    'request("/api/studio-evidence/capture"',
    "当前工程安全证据",
    "生成安全证据图",
    "generateEvidenceButton",
    "selectPrimarySafetyIssue",
    "loadProjectEvidence",
    "generateEvidenceImage",
    "真实安全证据图",
    "imageDataUrl",
    "openLightbox",
    "buildIssueGroups",
    "renderIssueGroups",
    "处同类问题",
    "跨层投影检查",
    "同层间距检查",
    "禁止执行",
    "人工确认",
    "铜层填充图元",
    'classList.add("demo-mode")',
    "demo-mode",
    "demo-command-deck",
    "demo-gauge-value",
    "demo-boundary-card",
    "demoLiveTitle",
    "demo-phase-rail",
    "demo-result-strip",
    "requestFullscreen",
    "replayJob",
    "file-drop-overlay",
    "hasFileDrag",
    "handleProjectDrop",
    "document.addEventListener(\"dragover\"",
    "document.addEventListener(\"drop\"",
    "本地密钥",
    "studio-ai-modal",
    "studio-ai-modal-save",
    "openStudioAiCredentialModal",
    "overlay.appendChild(form);",
    "apiKeyConfigured",
    "/api/studio-local-key",
    "AI 安全研判",
    "只读建议 · 不参与检测判定",
    "renderStudioAiPanel",
    "loadStudioAiModels",
    "候选修复策略（只读建议）",
    "AI 仅提供只读建议，不参与检测判定",
    'request("/api/models"',
    'request("/api/decide"',
    '"/api/studio-agent-context"',
    "studio-ai-panel",
    "loadReplayJob",
    "REAL RUN REPLAY",
    "clearReplayMode",
    "studio-live-detection-start",
    "replayMode",
    "resumeSavedDetection({replay: true})",
    "历史真实运行回放",
    "academic-cover",
    "studio-cover.svg",
    "studio-icon.svg",
    "RESEARCH PROTOTYPE · DETERMINISTIC EDA SAFETY",
    "Deterministic Safety Verification for Electronic Design Automation",
    "SCOPE &amp; LIMITATIONS",
    "VERIFICATION<br>WORKFLOW",
):
    assert marker in STUDIO, f"missing Studio marker: {marker}"

assert 'request("/api/detect"' not in STUDIO
assert STUDIO.count('request("/api/detect/jobs"') == 1
assert STUDIO.count('request("/api/detect/jobs/cancel"') == 1
assert 'resumeSavedDetection();' in STUDIO
assert 'id="studioAiPanel"' in STUDIO
assert 'id="studio-blue-white-theme"' in STUDIO
assert "--danger: #d97706" in STUDIO
assert "border-left: 4px solid #d97706" in STUDIO
assert '<span class="academic-tag warn">禁止自动放行</span>' in STUDIO
assert "data-studio-ai-panel" not in STUDIO
assert (
    STUDIO.index('id="boardTabs"')
    < STUDIO.index('id="studioAiPanel"')
    < STUDIO.index('class="workbench"')
)
assert "studio-ai-candidates" in STUDIO
assert "当前筛选条件下没有问题可供 AI 研判。" in STUDIO
assert 'dropZone.addEventListener("drop"' not in STUDIO
assert "def configure_local_model_key(" in SERVER
assert "def update_local_env_file(" in SERVER
assert 'parsed.path == "/api/studio-local-key"' in SERVER
assert 'apiKeyConfigured' in SERVER
assert '.env.local' in START_SCRIPT
assert "set -a" in START_SCRIPT
assert "history.replaceState" in STUDIO
assert 'query.delete("replayJob")' in STUDIO
assert "state.busy && state.replay" in STUDIO
assert 'if (!initial.get("replayJob"))' in STUDIO
assert 'resumeSavedDetection({replay: true})' in STUDIO
assert 'title = params.get("replayJob")' not in STUDIO
assert (
    'demoPill.textContent = params.get("replayJob")'
    not in STUDIO
)
assert STUDIO.count('request("/api/studio-evidence"') == 1
assert STUDIO.count('request("/api/studio-evidence/capture"') == 1
assert "loadEvidenceGallery()" not in STUDIO
assert (
    STUDIO.index('id="results"')
    < STUDIO.index('id="evidenceSection"')
    < STUDIO.index('id="boardTabs"')
), "evidence controls must stay inside detection results"


for obsolete in (
    "COMPETITION DEMO",
    "MISSION CONTROL",
    "SAFETY ENVELOPE",
):
    assert obsolete not in STUDIO, (
        f"obsolete cyber-style label still present: {obsolete}"
    )

for forbidden in (
    "/api/apply",
    "/api/plan",
    "/api/safe-run",
    "apply_plan",
    "safe_run",
    "saveProject(",
    "eval(",
    "new Function",
    "http://",
    "https://",
    "SAFETY GATE",
    "PrimitiveFill",
):
    assert forbidden not in STUDIO, (
        f"Studio must stay read-only and local; found: {forbidden}"
    )

assert (
    'parsed.path in {"/", "/studio", "/studio/"}' in SERVER
), "Studio route is missing"
assert 'parsed.path == "/api/studio-evidence"' in SERVER
assert 'parsed.path == "/api/studio-evidence/capture"' in SERVER
assert "def load_studio_evidence(" in SERVER
assert "def capture_studio_evidence(" in SERVER
assert "def cache_studio_job_context(" in SERVER
assert 'parsed.path == "/api/studio-agent-context"' in SERVER
assert "def acquire_managed_headless_project(" in SERVER
assert "def release_managed_headless_project(" in SERVER
assert 'env=session["env"]' in SERVER
assert "def run_model_comparison(" in SERVER
assert "run_model_comparison(payload)" in SERVER
assert "context_args = [str(CONTEXT_BIN)" not in SERVER
assert 'parsed.path == "/api/studio/resolve-drop"' in SERVER
assert "from studio_drop import (" in SERVER
assert "def resolve_studio_drop_project(" in DROP
assert "def normalize_studio_drop_name(" in DROP
assert "def _is_complete_eprj3_index(" in DROP
assert "EDA_STUDIO_DROP_ROOTS" in DROP
assert "def studio_project_key(" in SERVER
assert '"studio.html"' in SERVER
assert 'href="/studio"' in INDEX
assert "Studio 可视化体检" in INDEX
assert "/studio?project=" in README
assert "autostart=1" in README
assert "window.studioBridge.getPathForFile" in README
assert "POST /api/studio/resolve-drop" in README
assert "EDA_STUDIO_DROP_ROOTS" in README


SPEC = importlib.util.spec_from_file_location(
    "studio_contract_server",
    ROOT / "web" / "server.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mNk+M/wHwAF/gL+Xc8WAAAAAElFTkSuQmCC"
)
with tempfile.TemporaryDirectory() as temp_dir:
    root = Path(temp_dir)
    project_a = root / "board-a.epro2"
    project_b = root / "board-b.epro2"
    project_a.write_bytes(b"board-a")
    project_b.write_bytes(b"board-b")
    runs_root = root / "runs"

    key_a = MODULE.studio_project_key(project_a)
    evidence_dir = runs_root / "studio-evidence" / key_a
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "safety-evidence-projected.png").write_bytes(PNG_BYTES)
    (evidence_dir / "manifest.json").write_text(
        json.dumps({
            "schemaVersion": 1,
            "projectKey": key_a,
            "generatedAtUnix": 1797412305,
            "project": {
                "kind": "epro2",
                "schematicName": "测试原理图",
            },
            "items": [{
                "layerMode": "projected",
                "pcbName": "测试板",
                "highVoltageNet": "强电网络",
                "lowVoltageNet": "弱电网络",
                "copperEdgeGapMm": 0.0,
                "requiredClearanceMm": 2.54,
                "copperOverlap": True,
            }],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    result = MODULE.load_studio_evidence(str(project_a), str(runs_root))
    assert result["ok"] is True
    assert result["available"] is True
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["label"] == "跨层投影检查"
    assert item["imageDataUrl"].startswith("data:image/png;base64,")
    assert item["copperOverlap"] is True
    assert result["project"] == {
        "kind": "epro2",
        "schematicName": "测试原理图",
    }

    other = MODULE.load_studio_evidence(str(project_b), str(runs_root))
    assert other["available"] is False
    assert other["items"] == []

    context_bin = root / "fake-context"
    visual_bin = root / "fake-visual-capture"
    context_bin.write_bytes(b"fake")
    visual_bin.write_bytes(b"fake")
    original_context = MODULE.CONTEXT_BIN
    original_visual = MODULE.VISUAL_CAPTURE_BIN
    original_run_binary = MODULE.run_binary
    original_acquire = MODULE.acquire_managed_headless_project
    original_release = MODULE.release_managed_headless_project
    seen_envs = []
    released_sessions = []

    def fake_run_binary(command, timeout=300, env=None):
        seen_envs.append(env)
        if "--session" not in command:
            return {
                "ok": True,
                "data": {
                    "sessionId": "session-1",
                    "projectId": "project-1",
                    "schematicName": "Schematic1",
                    "pageName": "P1",
                },
            }
        output = Path(command[command.index("--output") + 1])
        output.write_bytes(PNG_BYTES)
        return {
            "ok": True,
            "data": {
                "annotationMode": "safety-copper-pair",
                "annotation": {"layerMode": "same-layer"},
            },
        }

    def fake_acquire(project):
        return {
            "project": str(project),
            "temporaryRoot": "",
            "cliPath": "fake-eda-cli",
            "sessionId": "session-1",
            "env": {"TEST_SESSION": "1"},
        }

    def fake_release(session):
        released_sessions.append(session)

    MODULE.CONTEXT_BIN = context_bin
    MODULE.VISUAL_CAPTURE_BIN = visual_bin
    MODULE.run_binary = fake_run_binary
    MODULE.acquire_managed_headless_project = fake_acquire
    MODULE.release_managed_headless_project = fake_release
    try:
        captured = MODULE.capture_studio_evidence({
            "project": str(project_b),
            "schematic": "Schematic1",
            "page": "P1",
            "pcbName": "控制板",
            "issue": {
                "code": "HIGH_LOW_VOLTAGE_CLEARANCE",
                "evidence": {
                    "layerMode": "same-layer",
                    "highVoltageObject": {"kind": "track"},
                    "lowVoltageObject": {"kind": "pour"},
                    "highVoltageNet": "HV",
                    "lowVoltageNet": "GND",
                    "copperEdgeGapMm": 1.0,
                    "requiredClearanceMm": 2.54,
                    "copperOverlap": False,
                },
            },
        }, str(runs_root))
        assert captured["available"] is True
        assert len(captured["items"]) == 1
        assert captured["items"][0]["label"] == "同层间距检查"
        assert captured["items"][0]["imageDataUrl"].startswith(
            "data:image/png;base64,"
        )
        assert captured["project"]["schematicName"] == "Schematic1"
        assert released_sessions
        assert any(
            env and env.get("TEST_SESSION") == "1"
            for env in seen_envs
        )

        reloaded = MODULE.load_studio_evidence(
            str(project_b),
            str(runs_root),
        )
        assert reloaded["available"] is True
        assert MODULE.load_studio_evidence(
            str(project_a),
            str(runs_root),
        )["items"][0]["label"] == "跨层投影检查"
    finally:
        MODULE.CONTEXT_BIN = original_context
        MODULE.VISUAL_CAPTURE_BIN = original_visual
        MODULE.run_binary = original_run_binary

with tempfile.TemporaryDirectory() as temp_dir:
    drop_root = Path(temp_dir)
    complete = drop_root / "EDA_FIXER_8Layer"
    (complete / "pcb").mkdir(parents=True)
    index = complete / "EDA_FIXER_8Layer.eprj3"
    index_bytes = b'{"name":"same"}'
    index.write_bytes(index_bytes)

    desktop = drop_root / "Desktop"
    desktop.mkdir()
    orphan = desktop / index.name
    orphan.write_bytes(index_bytes)

    windows_input = r"C:\Users\23012\Desktop\demo.eprj3"
    wsl_unc_input = r"\\wsl.localhost\Ubuntu\home\dai\demo.eprj3"
    file_url_input = "file:///C:/Users/23012/Desktop/demo.eprj3"

    expected_windows = (
        windows_input
        if os.name == "nt"
        else "/mnt/c/Users/23012/Desktop/demo.eprj3"
    )
    expected_wsl_unc = (
        wsl_unc_input
        if os.name == "nt"
        else "/home/dai/demo.eprj3"
    )
    expected_file_url = (
        "C:/Users/23012/Desktop/demo.eprj3"
        if os.name == "nt"
        else "/mnt/c/Users/23012/Desktop/demo.eprj3"
    )

    assert (
        MODULE.normalize_project_path(windows_input)
        == expected_windows
    )
    assert (
        MODULE.normalize_project_path(wsl_unc_input)
        == expected_wsl_unc
    )
    assert (
        MODULE.normalize_project_path(file_url_input)
        == expected_file_url
    )

    if os.name == "nt":
        assert (
            MODULE.normalize_project_path(
                "/mnt/c/Users/23012/Desktop/demo.eprj3"
            )
            == r"C:\Users\23012\Desktop\demo.eprj3"
        )

    by_file = MODULE.resolve_studio_drop_project(
        index.name,
        len(index_bytes),
        "file",
        roots=[drop_root],
    )
    assert by_file == [str(index.resolve())], by_file

    by_directory = MODULE.resolve_studio_drop_project(
        "EDA_FIXER_8Layer",
        None,
        "directory",
        roots=[drop_root],
    )
    assert by_directory == [str(index.resolve())], by_directory

    wrong_size = MODULE.resolve_studio_drop_project(
        index.name,
        len(index_bytes) + 1,
        "file",
        roots=[drop_root],
    )
    assert wrong_size == []

    duplicate = drop_root / "copy" / "EDA_FIXER_8Layer"
    (duplicate / "pcb").mkdir(parents=True)
    duplicate_index = duplicate / index.name
    duplicate_index.write_bytes(index_bytes)
    duplicate_matches = MODULE.resolve_studio_drop_project(
        index.name,
        len(index_bytes),
        "file",
        roots=[drop_root],
    )
    assert len(duplicate_matches) == 2, duplicate_matches

    archive = drop_root / "demo.epro2"
    archive.write_bytes(b"archive")
    archive_matches = MODULE.resolve_studio_drop_project(
        archive.name,
        archive.stat().st_size,
        "file",
        roots=[drop_root],
    )
    assert archive_matches == [str(archive.resolve())]


with tempfile.TemporaryDirectory() as temp_dir:
    runs_root = Path(temp_dir) / "runs"
    store = MODULE.JobStore(MODULE.jobs_root_for(runs_root))
    job_id = store.enqueue(
        "detect",
        {
            "project": "/tmp/studio-ai-demo.eprj3",
            "schematic": "Schematic1",
            "page": "P1",
        },
    )
    store.complete(
        job_id,
        {
            "ok": True,
            "issues": [],
            "pcb": {"pcbTotal": 1},
            "pcbBoards": [{"pcbName": "Demo"}],
        },
    )
    cached = MODULE.cache_studio_job_context(
        {"jobId": job_id},
        str(runs_root),
    )
    assert cached["ok"] is True
    assert cached["jobId"] == job_id
    token = cached["agentContextToken"]
    cache_dir = runs_root / ".detect-cache"
    assert (cache_dir / f"{token}.detect.json").is_file()
    assert (cache_dir / f"{token}.context.json").is_file()


with tempfile.TemporaryDirectory() as temp_dir:
    env_file = Path(temp_dir) / ".env.local"
    secret = "sk-test-value"
    saved = MODULE.configure_local_model_key(
        {
            "envName": "DEEPSEEK_API_KEY",
            "key": secret,
        },
        allowed_env_names={"DEEPSEEK_API_KEY"},
        env_path=env_file,
        apply_environment=False,
    )
    assert saved == {
        "ok": True,
        "envName": "DEEPSEEK_API_KEY",
        "configured": True,
        "persistent": True,
    }
    assert env_file.is_file()

    if os.name == "nt":
        acl = subprocess.run(
            ["icacls", str(env_file)],
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="replace",
            check=False,
        )
        assert acl.returncode == 0, acl.stderr or acl.stdout
        acl_text = (acl.stdout or "").lower()
        username = os.environ.get("USERNAME", "").lower()
        assert username and username in acl_text
        assert "(i)" not in acl_text
    else:
        assert env_file.stat().st_mode & 0o777 == 0o600

    content = env_file.read_text(encoding="utf-8")
    assert "DEEPSEEK_API_KEY" in content
    assert secret in content

    cleared = MODULE.configure_local_model_key(
        {
            "envName": "DEEPSEEK_API_KEY",
            "key": "",
        },
        allowed_env_names={"DEEPSEEK_API_KEY"},
        env_path=env_file,
        apply_environment=False,
    )
    assert cleared["configured"] is False
    assert "DEEPSEEK_API_KEY" not in env_file.read_text(
        encoding="utf-8"
    )

print("Studio contract tests passed")
