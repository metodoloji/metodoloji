"""E-309: STRUCT declarations and comment frontmatter reach the story record flow."""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.guard as guard  # noqa: E402
import modules.story_records as sr  # noqa: E402

STORY = """<!--
experiment_refs:
  - id: STRUCT-051
    scope: "AC-001"
    status: declared
-->

## Story

## Acceptance Criteria

1. [AC-001] **[HYPOTHESIS]** **Given** a path **When** read **Then** linked
   - Experiment: STRUCT-051
   - Type: agent-verifiable
   - Measured: false
   - Verify: `true`
"""

DECLARATION = """# Structural Scope: STRUCT-051 — test declaration

- **Status:** declared
- **Justification:** This test path makes no measurable claim and only proves a STRUCT declaration resolves for the story gate.
- **Scope:** src/**
- **Declared:** 16.12.2026
- **Reviewed-By:**
"""


def test_comment_frontmatter_is_parsed():
    refs = sr._parse_experiment_refs(STORY)
    assert [r["id"] for r in refs] == ["STRUCT-051"]
    assert refs[0]["status"] == "declared"


def test_table_refs_row_accepts_struct():
    story = "| Experiment Refs | STRUCT-051 (declared) |\n"
    assert sr._table_experiment_linked(story) is True


def test_guard_accepts_existing_struct_and_refuses_missing(tmp_path):
    struct_dir = tmp_path / "docs" / "development" / "structural"
    struct_dir.mkdir(parents=True)
    (struct_dir / "STRUCT-051.md").write_text(DECLARATION, encoding="utf-8")
    (tmp_path / "docs" / "experiments").mkdir(parents=True)

    valid, reason, _ = guard._validate_story_experiment_refs(STORY, str(tmp_path))
    assert valid is True, reason

    missing = STORY.replace("STRUCT-051", "STRUCT-999")
    valid, reason, _ = guard._validate_story_experiment_refs(missing, str(tmp_path))
    assert valid is False
    assert "STRUCT-999" in reason


def test_generator_reads_comment_refs_and_marks_hypothesis_ac():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "gen_under_test", PLUGIN / "scripts" / "create-methodology-record.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    meta = gen.extract_story_metadata(STORY)
    assert [r["id"] for r in meta["experiment_refs"]] == ["STRUCT-051"]
    ac = meta["acceptance_criteria"][0]
    assert ac["experiment"] == "STRUCT-051"
    assert ac["is_hypothesis"] is True
