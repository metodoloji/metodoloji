"""Story-advisory state, questions and evaluation (phase 2, offline)."""

from __future__ import annotations

import json
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[3]
SCRIPTS = PLUGIN / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import jev as cli  # noqa: E402
import jev_questions as q  # noqa: E402

STORY = """# Story: S-901 — fixture

- **Rigor Tier:** 1
- **Code Scope:** src/http/**

## Acceptance Criteria

- [AC-001] **Given** a request **When** it times out **Then** it retries once
  - Experiment: E-001
  - Type: agent-verifiable
  - Measured: true
  - Verify: pytest tests/http/test_retry.py
- [AC-002] **Given** a response **When** rendered **Then** it looks right
  - Experiment: —
  - Type: user-evaluable
  - Measured: false
  - Verify: manual inspection

## Definition of Done

- [ ] DoD-001 Retry counter is visible in the metrics endpoint
  - Verify: curl /metrics | grep retry
- [ ] DoD-002 Code reviewed

## Technical Tasks

- [ ] Write the retry wrapper in src/http/client.py (AC-001)
- [ ] Touch docs/http.md (AC-002)
"""


def _project(tmp_path):
    (tmp_path / "docs" / "experiments").mkdir(parents=True)
    (tmp_path / ".metodoloji").mkdir()
    return tmp_path


def test_state_uses_existing_parsers(tmp_path):
    root = _project(tmp_path)
    story, error = cli.story_from_text(STORY, tmp_path / "S-901.md", root)
    assert error is None
    assert story["id"] == "S-901"
    assert story["declared_tier"] == 1
    assert story["code_scope"] == "src/http/**"
    assert story["acs"][0]["text"].startswith("[AC-001]")
    assert story["acs"][1]["verify"] == "manual inspection"
    assert [item["id"] for item in story["dod"]] == ["DoD-001", "DoD-002"]
    assert "retry wrapper" in story["tasks"]


def test_questions_cover_tier_acs_dod_and_scope(tmp_path):
    story, _ = cli.story_from_text(STORY, tmp_path / "S-901.md", _project(tmp_path))
    questions, skipped = cli.story_questions(story)
    assert set(questions) == {
        "implied_tier", "ac_is_testable.AC-001", "ac_is_testable.AC-002",
        "dod_is_observable.DoD-001", "dod_is_observable.DoD-002",
        "task_outside_scope"}
    assert skipped == {}
    assert questions["ac_is_testable.AC-001"]["instructions"].endswith(
        "without a human reading prose?")


def test_evaluation_only_warns_upward_tiers():
    story = {"id": "S-901", "declared_tier": 1}
    answers = {"implied_tier": {"type": "choice", "choice": "3",
                                "probabilities": {"1": 0.1, "2": 0.04,
                                                  "3": 0.86}}}
    signals = cli.evaluate_story(answers, story)
    assert signals[0]["code"] == "tier_understated"
    assert signals[0]["p"] == 0.86

    lower = {"implied_tier": {"type": "choice", "choice": "2",
                              "probabilities": {"2": 0.95}}}
    assert cli.evaluate_story(lower, {"declared_tier": 3}) == []


def test_evaluation_bands_per_item_and_names_subject():
    signals = cli.evaluate_story({
        "ac_is_testable.AC-002": {"type": "noul", "noul": 0.2},
        "dod_is_observable.DoD-002": {"type": "noul", "noul": 0.5},
    }, {"declared_tier": 1})
    assert [(s["code"], s["severity"], s["subject"]) for s in signals] == [
        ("ac_not_testable", "needs-review", "AC-002"),
        ("dod_observability_unclear", "advisory", "DoD-002"),
    ]
    note = cli.story_note_line({"signals": signals,
                                "model_answered": "jev-test",
                                "request_sha256": "a" * 64})
    assert "AC-002 0.80" in note and "DoD-002 0.50" in note
    assert "+" not in note


def test_cli_dry_run_needs_no_key(tmp_path, capsys):
    root = _project(tmp_path)
    story_path = root / "S-901.md"
    story_path.write_text(STORY, encoding="utf-8")
    code = cli.main(["check-story", "--story", "S-901.md",
                     "--project-root", str(root), "--dry-run", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["surface"] == "story-advisory"
    assert payload["target"]["id"] == "S-901"
    assert payload["questions"] == [
        "implied_tier", "ac_is_testable.AC-001", "ac_is_testable.AC-002",
        "dod_is_observable.DoD-001", "dod_is_observable.DoD-002",
        "task_outside_scope"]
