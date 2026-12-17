"""E-316: scaffolded skills start with the progress visibility contract."""

from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "skills" / "workflow-builder" / "assets" / "SKILL-template.md"
INIT = ROOT / "skills" / "workflow-builder" / "scripts" / "init_skill.py"

CONTRACT_ELEMENTS = (
    "notifications, not pauses",
    "▶️",
    "✅",
    "10 or more consecutive tool calls",
    "Şu an X'i inceliyorum çünkü Y",
    "{communication_language}",
    "subagent prompt",
)


def test_template_carries_progress_contract():
    text = TEMPLATE.read_text(encoding="utf-8")
    assert "## Progress Visibility" in text
    for element in CONTRACT_ELEMENTS:
        assert element in text, element


def test_template_keeps_scaffold_structure():
    text = TEMPLATE.read_text(encoding="utf-8")
    for marker in ("BUILDER SCAFFOLD GUIDANCE", "{skill-name}",
                   "## Resolution rules", "## On Activation"):
        assert marker in text, marker


def test_init_skill_scaffold_carries_contract(tmp_path):
    proc = subprocess.run(
        [sys.executable, str(INIT), "--name", "Sample Skill",
         "--dest", str(tmp_path)],
        capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    skill_md = (tmp_path / "sample-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "## Progress Visibility" in skill_md
    for element in CONTRACT_ELEMENTS:
        assert element in skill_md, element
    assert "name: sample-skill" in skill_md
    assert "BUILDER SCAFFOLD GUIDANCE" in skill_md
