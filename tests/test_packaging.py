"""Checks for packaging metadata, CI, docs and the realistic fake video frame."""

from __future__ import annotations

import importlib
import re
import tomllib
from pathlib import Path

import cv2

from kestrel_e88.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[1]


def _pyproject() -> dict:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_console_script_and_python_dotenv_dependency_are_declared() -> None:
    project = _pyproject()["project"]
    assert project["requires-python"] == ">=3.11"
    dependencies = project["dependencies"]
    assert any(dep.startswith("python-dotenv") for dep in dependencies), dependencies
    assert project["scripts"] == {"kestrel-e88": "kestrel_e88.__main__:main"}

    module_name, attr = project["scripts"]["kestrel-e88"].split(":")
    main = getattr(importlib.import_module(module_name), attr)
    assert callable(main)


def test_ci_workflow_runs_frozen_sync_lint_typecheck_and_tests() -> None:
    workflow = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert workflow.is_file()
    text = workflow.read_text(encoding="utf-8")
    for marker in (
        "uv sync --frozen",
        "uv run ruff check .",
        "uv run ty check --python .venv kestrel_e88",
        "uv run pytest",
        'python-version: "3.12"',
    ):
        assert marker in text, marker


def test_gitignore_excludes_runtime_artifacts_and_secrets() -> None:
    lines = {
        line.strip()
        for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    }
    for entry in (".env", "logs/", "captures/", "data/", ".venv/"):
        assert entry in lines, entry


def test_env_example_documents_every_new_setting() -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    keys = set(re.findall(r"^([A-Z][A-Z0-9_]*)=", text, flags=re.MULTILINE))
    expected = {
        "DRONE_IP",
        "CONTROL_PORT",
        "VIDEO_PORT",
        "CONTROL_RATE",
        "FRONTEND_TIMEOUT_S",
        "CONTROL_FAILSAFE_TIMEOUT_S",
        "WEB_HOST",
        "WEB_PORT",
        "ALLOWED_HOSTS",
        "CAPTURES_DIR",
        "INPUT_CONFIG_PATH",
        "DIAGNOSTICS_ENABLED",
        "DIAGNOSTICS_DIR",
        "DIAGNOSTICS_MAX_BYTES",
        "DIAGNOSTICS_BACKUPS",
        "PLUGINS_ENABLED",
        "ENHANCE_ENABLED",
        "ENHANCE_OPENCV_THREADS",
        "LOG_LEVEL",
        "RC_DEBUG_PACKETS",
        "FLIGHT_LOG_CONTROLS",
    }
    missing = expected - keys
    assert not missing, missing
    autopilot = {key for key in keys if key.startswith("AUTOPILOT_")}
    assert len(autopilot) == 16
    assert "AUTOPILOT_START_COUNTDOWN_S" in autopilot
    assert "ENHANCE_ENABLED" in keys

    # .env.example values equal the code defaults (dataclass defaults).
    settings = Settings()
    example = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        # Strip inline comments the same way python-dotenv does when quoted/unquoted.
        match = re.match(r"^[^#]*", value)
        value = (match.group(0) if match else value).strip().strip('"').strip("'")
        example[key] = value
    assert example["DRONE_IP"] == settings.drone_ip
    assert example["CONTROL_PORT"] == str(settings.control_port)
    assert example["VIDEO_PORT"] == str(settings.video_port)
    assert example["WEB_PORT"] == str(settings.web_port)
    assert example["INPUT_CONFIG_PATH"] == "data/input.json"
    assert example["DIAGNOSTICS_ENABLED"] == "true"
    assert example["ENHANCE_OPENCV_THREADS"] == str(settings.enhancement.opencv_threads)


def test_readme_documents_new_features_and_architecture() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    for marker in (
        "kestrel-e88",
        "### WebSocket control (`/ws`)",
        "### Browser input push (`/ws/ui`)",
        "### Touch — `Touch` mode",
        "### Global hotkeys",
        "## 🔒 Arming & preflight",
        "### HTTP security (no authentication by design)",
        "ALLOWED_HOSTS",
        "INPUT_CONFIG_PATH",
        "DIAGNOSTICS_ENABLED",
        "RC_DEBUG_PACKETS",
        "ENHANCE_OPENCV_THREADS",
        "AUTOPILOT_HOVER_DURATION_S",
        "AUTOPILOT_ROTATE_DURATION_S",
        "AUTOPILOT_FIGURE8_LEG_S",
        "TimedHoverPlugin",
        "SlowRotatePlugin",
        "Figure8Plugin",
        "CaptureService",
        "DiagnosticsRecorder",
        "InputConfigStore",
        "SecurityMiddleware",
        "tests/test_fake_drone_integration.py",
        ".github/workflows/ci.yml",
        "docs/decisions",
    ):
        # Some names only appear in layout/ADRs; check the directories separately.
        if marker == "docs/decisions":
            assert (REPO_ROOT / "docs" / "decisions").is_dir()
            continue
        assert marker in readme, marker


def test_fake_drone_frame_is_realistic_640x480_jpeg() -> None:
    frame_path = REPO_ROOT / "scratch" / "fake_frame.jpg"
    image = cv2.imread(str(frame_path))
    assert image is not None
    assert image.shape == (480, 640, 3)
    ok, encoded = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 60])
    assert ok and encoded.tobytes()[:2] == b"\xff\xd8"
