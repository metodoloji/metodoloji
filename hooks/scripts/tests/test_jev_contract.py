"""E-311: Jev contract edges — cache, answer probabilities, artifact, batches, scope."""

from __future__ import annotations

import json
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[3]
SCRIPTS = PLUGIN / "hooks" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import jev as cli  # noqa: E402
import jev_questions as q  # noqa: E402
import jev_runtime as rt  # noqa: E402

QUESTIONS = {
    "n": {"type": "noul", "criteria": {"true": "yes", "false": "no"}},
    "q": {"type": "choice", "criteria": {"a": "first", "b": "second"}},
    "s": {"type": "score", "criteria": ["zero", "one", "two"]},
}

DECLARATION = """# Structural Scope: STRUCT-051 — test declaration

- **Status:** declared
- **Justification:** This test path makes no measurable claim and only proves a STRUCT declaration resolves for story scope.
- **Scope:** src/**
- **Declared:** 16.12.2026
- **Reviewed-By:**
"""

STORY = """# Story: S-901 — structural scope bench

Status: ready-for-dev

- **Rigor Tier:** 2

## Story

As a maintainer I want a scope from the declaration.

## Acceptance Criteria

1. [AC-001] **Given** a declared path **When** read **Then** scoped
   - Experiment: STRUCT-051
   - Type: agent-verifiable
   - Measured: false
   - Verify: `true`

## Technical Tasks

- [ ] Task 1: touch src/a.py
"""


def _result_stub(**overrides) -> dict:
    base = {
        "ok": True, "answers": {}, "model": "jev-test",
        "model_requested": "jev-test", "usage": {}, "error": None,
        "detail": "", "cached": False, "request_sha256": "a" * 64,
        "state_sha256": "b" * 64, "elapsed_ms": 1, "prompt_version": 1,
        "state_truncated": False, "partial": False,
    }
    base.update(overrides)
    return base


def _artifact(message: str = "ok", p: float = 0.5) -> dict:
    return rt.new_artifact(
        surface="record-preflight",
        target={"kind": "record", "id": "E-901",
                "path": "docs/experiments/E-901.md", "sha256": "c" * 64},
        result=_result_stub(), answers={},
        signals=[{"code": "theory_unclear", "question": "theory_is_mechanism",
                  "subject": None, "p": p, "severity": "advisory",
                  "message": message}],
        untrusted_inputs=["record"], now=lambda: 1000.0)


def _write_cache(cache, key: str, envelope: dict) -> pathlib.Path:
    path = cache._path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(envelope), encoding="utf-8")
    return path


def test_empty_answer_cache_is_a_miss_and_discarded(tmp_path):
    cache = rt.Cache(tmp_path, 168, now=lambda: 1000.0)
    key = cache.key("jev-1.14.0", {"probe": 1}, QUESTIONS)
    path = _write_cache(cache, key, {
        "schema": q.SCHEMA_CACHE, "cache_key": key, "created_at": 1000,
        "ttl_hours": 168, "model": "jev-1.14.0", "answers": {}, "usage": {}})
    assert cache.get(key) is None
    assert not path.exists()


def test_wrong_schema_cache_is_a_miss_and_discarded(tmp_path):
    cache = rt.Cache(tmp_path, 168, now=lambda: 1000.0)
    key = cache.key("jev-1.14.0", {"probe": 2}, QUESTIONS)
    path = _write_cache(cache, key, {
        "schema": "wrong/v0", "cache_key": key, "created_at": 1000,
        "ttl_hours": 168, "model": "jev-1.14.0",
        "answers": {"n": {"type": "noul", "noul": 0.5}}, "usage": {}})
    assert cache.get(key) is None
    assert not path.exists()


def test_valid_cache_roundtrip(tmp_path):
    cache = rt.Cache(tmp_path, 168, now=lambda: 1000.0)
    key = cache.key("jev-1.14.0", {"probe": 9}, QUESTIONS)
    cache.put(key, "jev-1.14.0", {"n": {"type": "noul", "noul": 0.5}}, {})
    hit = cache.get(key)
    assert hit is not None and hit["answers"]["n"]["noul"] == 0.5


def test_parse_answers_rejects_out_of_range_and_non_finite_values():
    parsed = rt.parse_answers(QUESTIONS, {
        "n": {"type": "noul", "noul": float("nan")},
        "q": {"type": "choice", "choice": "a", "confidence": 1.5,
              "probabilities": {"a": 1.2, "b": -0.1, "c": 0.5,
                                "d": float("nan")}},
    })
    assert "n" not in parsed
    assert parsed["q"]["probabilities"] == {}
    assert "confidence" not in parsed["q"]

    valid = rt.parse_answers(QUESTIONS, {
        "q": {"type": "choice", "choice": "b", "confidence": 0.6,
              "probabilities": {"a": 0.4, "b": 0.6}},
        "s": {"type": "score", "score": 1, "confidence": 0.7,
              "probabilities": {"0": 0.1, "1": 0.7, "2": 0.2}},
    })
    assert valid["q"]["probabilities"] == {"a": 0.4, "b": 0.6}
    assert valid["q"]["confidence"] == 0.6
    assert valid["s"]["score"] == 1


def test_artifact_rejects_signal_probability_outside_unit_interval():
    for p in (1.2, -0.1, float("nan"), float("inf")):
        issues = rt.validate_artifact(_artifact(p=p))
        assert any("probability" in issue for issue in issues), p
    assert rt.validate_artifact(_artifact(p=0.5)) == []


def test_artifact_rejects_forbidden_gate_vocabulary():
    for word in ("PASS", "FAIL", "verified", "APPROVED", "DENY", "REJECTED"):
        issues = rt.validate_artifact(_artifact(message=word))
        assert any("vocabulary" in issue for issue in issues), word


def test_negative_budget_counter_is_sanitized(tmp_path):
    budget_dir = tmp_path / ".metodoloji"
    budget_dir.mkdir(parents=True)
    (budget_dir / "jev-budget.json").write_text(json.dumps({
        "schema": q.SCHEMA_BUDGET, "utc_date": "1970-01-01", "calls": -5,
    }), encoding="utf-8")
    budget = rt.Budget(tmp_path, 2, now=lambda: 1000.0)
    assert budget.snapshot()["calls"] == 0
    assert budget.reserve() is None
    assert budget.snapshot()["calls"] == 1


def test_review_dry_run_batches_follow_per_group_batches(tmp_path, capsys):
    (tmp_path / ".metodoloji").mkdir()
    findings = {
        "schema": q.SCHEMA_FINDINGS, "review_id": "QR-901",
        "review_mode": "full",
        "findings": [
            {"id": str(i), "title": "same words here",
             "detail": "the same body", "triage_severity": "low"}
            for i in range(1, 31)
        ],
    }
    (tmp_path / "findings.json").write_text(json.dumps(findings),
                                            encoding="utf-8")
    code = cli.main(["review", "--findings", "findings.json",
                     "--project-root", str(tmp_path), "--dry-run", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    # 60 finding questions = 2 batches; 20 pair questions = 1 more batch.
    assert payload["batches"] == 3
    assert len(payload["questions"]) == 80


def test_story_scope_uses_struct_declaration(tmp_path):
    struct_dir = tmp_path / "docs" / "development" / "structural"
    struct_dir.mkdir(parents=True)
    (struct_dir / "STRUCT-051.md").write_text(DECLARATION, encoding="utf-8")
    story, error = cli.story_from_text(STORY, pathlib.Path("S-901.md"), tmp_path)
    assert error is None
    assert story["code_scope"] == "src/**"
    questions, skipped = cli.story_questions(story)
    assert "task_outside_scope" in questions
    assert skipped == {}


def test_story_scope_resolves_slugged_struct_and_continuation(tmp_path):
    struct_dir = tmp_path / "docs" / "development" / "structural"
    struct_dir.mkdir(parents=True)
    declaration = DECLARATION.replace("- **Scope:** src/**",
                                      "- **Scope:** src/**,\n  package.json")
    (struct_dir / "STRUCT-051-scaffold.md").write_text(declaration,
                                                       encoding="utf-8")
    story, error = cli.story_from_text(STORY, pathlib.Path("S-901.md"), tmp_path)
    assert error is None
    assert story["code_scope"] == "src/**, package.json"


def test_story_scope_refuses_ambiguous_struct_id(tmp_path):
    struct_dir = tmp_path / "docs" / "development" / "structural"
    struct_dir.mkdir(parents=True)
    (struct_dir / "STRUCT-051.md").write_text(DECLARATION, encoding="utf-8")
    (struct_dir / "STRUCT-051-copy.md").write_text(DECLARATION,
                                                    encoding="utf-8")
    story, error = cli.story_from_text(STORY, pathlib.Path("S-901.md"), tmp_path)
    assert error is None
    assert story["code_scope"] == ""


def test_story_scope_ignores_archived_struct_declaration(tmp_path):
    archive = tmp_path / "docs" / "development" / "structural" / "archive"
    archive.mkdir(parents=True)
    (archive / "STRUCT-051.md").write_text(DECLARATION, encoding="utf-8")
    story, error = cli.story_from_text(STORY, pathlib.Path("S-901.md"), tmp_path)
    assert error is None
    assert story["code_scope"] == ""


def test_story_scope_resolves_unpadded_struct_id(tmp_path):
    struct_dir = tmp_path / "docs" / "development" / "structural"
    struct_dir.mkdir(parents=True)
    (struct_dir / "STRUCT-51.md").write_text(DECLARATION, encoding="utf-8")
    story, error = cli.story_from_text(
        STORY.replace("STRUCT-051", "STRUCT-51"),
        pathlib.Path("S-901.md"), tmp_path)
    assert error is None
    assert story["code_scope"] == "src/**"


def test_story_scope_ignores_invalid_struct_declaration(tmp_path):
    struct_dir = tmp_path / "docs" / "development" / "structural"
    struct_dir.mkdir(parents=True)
    (struct_dir / "STRUCT-051.md").write_text(
        DECLARATION.replace("**Status:** declared", "**Status:** draft"),
        encoding="utf-8")
    story, error = cli.story_from_text(STORY, pathlib.Path("S-901.md"), tmp_path)
    assert error is None
    assert story["code_scope"] == ""


def test_story_scope_uses_active_struct_beside_archived_duplicate(tmp_path):
    struct_dir = tmp_path / "docs" / "development" / "structural"
    struct_dir.mkdir(parents=True)
    (struct_dir / "STRUCT-051.md").write_text(DECLARATION, encoding="utf-8")
    archive = struct_dir / "archive"
    archive.mkdir()
    (archive / "STRUCT-051.md").write_text("x", encoding="utf-8")
    story, error = cli.story_from_text(STORY, pathlib.Path("S-901.md"), tmp_path)
    assert error is None
    assert story["code_scope"] == "src/**"
