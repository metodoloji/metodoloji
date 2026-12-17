"""E-317: workflow-builder requires and checks the progress visibility contract."""

from __future__ import annotations

import importlib.util
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
PREPASS = ROOT / "skills" / "workflow-builder" / "scripts" / "prepass-workflow-integrity.py"
PRINCIPLES = ROOT / "skills" / "workflow-builder" / "references" / "skill-quality-principles.md"
BUILD = ROOT / "skills" / "workflow-builder" / "references" / "build-process.md"


def _load_prepass():
    spec = importlib.util.spec_from_file_location("prepass_workflow_integrity", PREPASS)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_prepass_flags_missing_progress_contract():
    module = _load_prepass()
    issues = module.check_progress_visibility(
        "---\nname: x\ndescription: x\n---\n\n## Overview\n\nBody.\n")
    assert len(issues) == 1
    assert issues[0]["severity"] == "high"
    assert issues[0]["category"] == "progress-visibility"


def test_prepass_accepts_progress_contract():
    module = _load_prepass()
    text = (
        "## Progress Visibility\n\nProgress updates are notifications, not pauses.\n"
        "- `▶️` start\n- `✅` done\n"
        "- 10 or more consecutive tool calls: emit a summary.\n")
    assert module.check_progress_visibility(text) == []


def test_builder_docs_require_progress_visibility():
    principles = PRINCIPLES.read_text(encoding="utf-8").lower()
    assert "progress visibility" in principles
    assert "10 or more consecutive tool calls" in principles
    build = BUILD.read_text(encoding="utf-8").lower()
    assert "progress visibility" in build
    assert "10+ tool-call heartbeat" in build


def test_prepass_cli_flags_fixture_without_contract(tmp_path):
    skill = tmp_path / "fixture"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: fixture\ndescription: 'Fixture. Use when testing.'\n---\n\n"
        "## Overview\n\nBody.\n\n## On Activation\n\n1. Run.\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(PREPASS), str(skill)],
        capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=60)
    assert "progress-visibility" in proc.stdout
