"""E-314: every executable skill instruction file emits progress notices."""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"

NEWLY_COVERED = (
    "checkpoint-preview/references/generate-trail.md",
    "create-story/references/discover-inputs.md",
    "dev-auto/references/compile-epic-context.md",
    "document-project/references/instructions.md",
    "prfaq/agents/artifact-analyzer.md",
    "prfaq/agents/web-researcher.md",
    "quick-dev/references/compile-epic-context.md",
    "quick-dev/references/sync-sprint-status.md",
    "workflow/references/authoring.md",
    "workflow/references/running.md",
)

SUBAGENT_PROMPTS = (
    "dev-auto/references/compile-epic-context.md",
    "prfaq/agents/artifact-analyzer.md",
    "prfaq/agents/web-researcher.md",
    "quick-dev/references/compile-epic-context.md",
)


def test_previously_missed_instruction_files_carry_progress_contract():
    for rel in NEWLY_COVERED:
        text = (SKILLS / rel).read_text(encoding="utf-8").lower()
        assert "progress visibility" in text, rel
        assert "not pauses" in text, rel


def test_subagent_prompts_carry_heartbeat_and_prompt_rule():
    for rel in SUBAGENT_PROMPTS:
        text = (SKILLS / rel).read_text(encoding="utf-8")
        assert "10+ consecutive tool calls" in text, rel
        assert "subagent prompt" in text.lower(), rel


def test_dev_story_continuous_execution_is_unchanged():
    dev = (SKILLS / "dev-story" / "SKILL.md").read_text(encoding="utf-8")
    assert "Absolutely DO NOT stop because of" in dev
    assert "Execute continuously without pausing until all tasks/subtasks are complete" in dev
    assert "Do NOT propose to pause for review until Step 9" in dev
