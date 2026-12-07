"""External-claims (check-source) question, evaluation and CLI (phase 4, offline)."""

from __future__ import annotations

import json
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[3]
SCRIPTS = PLUGIN / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import jev as cli  # noqa: E402
import jev_questions as q  # noqa: E402

CLAIM = "The cache expires after 24 hours."
QUOTE = "Cache entries are evicted once the 24-hour TTL has elapsed."


def test_questions_are_wired_to_the_surface():
    for key in ("supports_claim", "contradicts_claim",
                "describes_other_version"):
        spec = q.spec_for(key)
        assert spec["surface"] == "external-claims"
        assert spec["type"] == "noul"
        question = cli.source_questions()[key]
        assert question["instructions"].startswith("Does the quoted passage")
        assert set(question["criteria"]) == {"true", "false"}


def test_bands_split_support_contradiction_and_unclear():
    assert cli.evaluate_source(
        {"supports_claim": {"type": "noul", "noul": 0.9},
         "contradicts_claim": {"type": "noul", "noul": 0.05}})[0]["code"] == "source_supports"
    contradicted = cli.evaluate_source(
        {"supports_claim": {"type": "noul", "noul": 0.05},
         "contradicts_claim": {"type": "noul", "noul": 0.9}})[0]
    assert contradicted["code"] == "source_contradicts"
    assert contradicted["severity"] == "needs-review"
    assert cli.evaluate_source(
        {"supports_claim": {"type": "noul", "noul": 0.25},
         "contradicts_claim": {"type": "noul", "noul": 0.10}}) == []
    # E-264: the shipped support band is 0.35, so a paraphrase at 0.50 counts.
    assert cli.evaluate_source(
        {"supports_claim": {"type": "noul", "noul": 0.50},
         "contradicts_claim": {"type": "noul", "noul": 0.05}})[0]["code"] == "source_supports"



def test_stale_version_is_an_independent_advisory():
    signals = cli.evaluate_source(
        {"supports_claim": {"type": "noul", "noul": 0.90},
         "contradicts_claim": {"type": "noul", "noul": 0.02},
         "describes_other_version": {"type": "noul", "noul": 0.75}})
    assert [signal["code"] for signal in signals] == [
        "source_supports", "source_stale"]


def test_note_line_covers_all_three_outcomes():
    assert "supports the claim" in cli.source_note_line(
        {"signals": [{"message": "quote supports the claim (0.90)"}]})
    assert "unclear" in cli.source_note_line({"signals": []})
    assert "not run" in cli.source_note_line(
        {"unavailable": {"reason": "disabled"}})


def test_dry_run_needs_no_network(tmp_path):
    assert cli.main(["check-source", "--claim", CLAIM, "--quote", QUOTE,
                     "--source-type", "docs", "--project-root", str(tmp_path),
                     "--dry-run"]) == cli.EXIT_OK


def test_live_path_reports_support_and_writes_note(tmp_path, monkeypatch):
    note = tmp_path / "note.md"

    def fake_ask(**kwargs):
        assert kwargs["surface"] == "external-claims"
        assert kwargs["state"]["claim"] == CLAIM
        assert kwargs["state"]["source_type"] == "docs"
        return {"ok": True,
                "answers": {"supports_claim": {"type": "noul", "noul": 0.91},
                            "contradicts_claim": {"type": "noul", "noul": 0.04}},
                "model": "jev-test", "model_requested": "jev-1.14.0",
                "usage": {}, "request_sha256": "a" * 64,
                "state_sha256": "b" * 64, "elapsed_ms": 1,
                "prompt_version": q.PROMPT_VERSION, "state_truncated": False,
                "partial": False, "batches": 1}

    monkeypatch.setattr(cli.runtime, "ask", fake_ask)
    rc = cli.main(["check-source", "--claim", CLAIM, "--quote", QUOTE,
                   "--source-type", "docs", "--project-root", str(tmp_path),
                   "--note-out", str(note)])
    assert rc == cli.EXIT_OK
    assert "supports the claim" in note.read_text(encoding="utf-8")


def test_usage_errors_are_rejected_before_any_call(tmp_path):
    assert cli.main(["check-source", "--claim", CLAIM, "--quote", "   ",
                     "--project-root", str(tmp_path)]) == cli.EXIT_USAGE
    assert cli.main(["check-source", "--claim", CLAIM, "--quote", QUOTE,
                     "--source-type", "rumour",
                     "--project-root", str(tmp_path)]) == cli.EXIT_USAGE
