"""E-313: every skill emits progress notices without pausing its run."""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"


def test_every_skill_carries_progress_visibility_contract():
    files = sorted(SKILLS.glob("*/SKILL.md"))
    assert files
    missing = [str(p.relative_to(ROOT)) for p in files
               if "progress visibility" not in p.read_text(encoding="utf-8").lower()
               and "progress notices" not in p.read_text(encoding="utf-8").lower()]
    assert missing == []


def test_dev_story_progress_rules_do_not_break_continuous_execution():
    text = (SKILLS / "dev-story" / "SKILL.md").read_text(encoding="utf-8")
    assert "▶️ Task X/Y" in text
    assert "✅ Task X/Y tamamlandı" in text
    assert "10 or more consecutive tool calls" in text
    assert "🔍 Doğrulanıyor" in text
    assert "Progress notifications are NOT pauses" in text
    assert "Absolutely DO NOT stop because of" in text
    assert "Execute continuously without pausing until all tasks/subtasks are complete" in text
    assert "Do NOT propose to pause for review until Step 9" in text


def test_quick_dev_and_dev_auto_carry_progress_notices():
    for rel in ("quick-dev/steps/step-03-implement.md", "quick-dev/steps/step-oneshot.md",
                "dev-auto/steps/step-03-implement.md"):
        text = (SKILLS / rel).read_text(encoding="utf-8")
        assert "▶️ Task X/Y" in text, rel
        assert "✅ Task X/Y tamamlandı" in text, rel
        assert "10 or more consecutive tool calls" in text, rel
    dev_auto = (SKILLS / "dev-auto" / "steps" / "step-03-implement.md").read_text(encoding="utf-8")
    assert "No human interaction: do not ask questions or wait for approval in this step." in dev_auto
