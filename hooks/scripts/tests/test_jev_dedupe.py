"""Deferred-dedupe ledger reading, pairing, evaluation and CLI (phase 4, offline)."""

from __future__ import annotations

import json
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[3]
SCRIPTS = PLUGIN / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import jev as cli  # noqa: E402
import jev_questions as q  # noqa: E402

LEDGER = """# Deferred work

### DW-1: Retry loop keeps a live timer after abort
status: open
origin: code review, 2026-12-01
location: src/retry.py:41
reason: the timeout is never cleared, so the event loop stays alive

### DW-2: Timeout survives an aborted retry
status: open
origin: code review, 2026-12-02
location: src/retry.py:77
reason: aborted requests leave the retry timer running

### DW-3: Docs omit the install step
status: open
origin: docs review, 2026-12-02
location: README.md:12
reason: a new user cannot install the tool

### DW-4: Retry timer leak
status: done 2026-12-03
origin: issue, 2026-11-20
location: src/retry.py:90
reason: fixed by clearing the handle

### DW-5: Fenced example that must not count
```
### DW-9: example inside a fence
status: open
location: src/nope.py:1
reason: documentation only
```
"""


def _write(tmp_path, text=LEDGER):
    path = tmp_path / "deferred-work.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_entries_skip_done_and_fenced_blocks():
    entries = cli.dedupe_entries(LEDGER)
    assert [entry["id"] for entry in entries] == ["DW-1", "DW-2", "DW-3"]
    assert entries[0]["file"] == "src/retry.py"
    assert entries[2]["location"] == "README.md:12"


def test_pairs_prefer_same_file_and_shared_words():
    entries = cli.dedupe_entries(LEDGER)
    pairs = cli.dedupe_pairs(entries)
    assert [(left["id"], right["id"]) for left, right in pairs] == [("DW-1", "DW-2")]


def test_pair_cap_is_respected():
    blocks = []
    for number in range(1, 13):
        blocks.append(f"### DW-{number}: Shared retry timer problem {number}\n"
                      f"status: open\nlocation: src/a.py:{number}\n"
                      f"reason: shared retry timer\n")
    entries = cli.dedupe_entries("\n".join(blocks))
    assert len(cli.dedupe_pairs(entries)) == 8


def test_questions_are_per_pair():
    entries = cli.dedupe_entries(LEDGER)
    state, questions = cli.dedupe_requests(entries, cli.dedupe_pairs(entries))
    assert list(questions) == ["same_work.DW-1.DW-2"]
    assert questions["same_work.DW-1.DW-2"]["type"] == "noul"
    assert "DW-1" in questions["same_work.DW-1.DW-2"]["instructions"]
    assert "DW-2" in questions["same_work.DW-1.DW-2"]["instructions"]
    assert q.spec_for("same_work")["surface"] == "deferred-dedupe"
    assert state["pairs"][0]["entry_a"]["id"] == "DW-1"


def test_evaluation_applies_the_085_band():
    high = cli.evaluate_dedupe(
        {"same_work.DW-1.DW-2": {"type": "noul", "noul": 0.91}})
    assert high and high[0]["code"] == "duplicate_candidate"
    assert high[0]["subject"] == "DW-1.DW-2"
    low = cli.evaluate_dedupe(
        {"same_work.DW-1.DW-2": {"type": "noul", "noul": 0.84}})
    assert low == []


def test_note_line_reports_candidates_and_unavailable():
    artifact = {"signals": [{"message": "possible duplicate: DW-1 ↔ DW-2 (0.91)"}]}
    assert "DW-1 ↔ DW-2" in cli.dedupe_note_line(artifact)
    assert "no duplicate candidates" in cli.dedupe_note_line({"signals": []})
    assert "not run" in cli.dedupe_note_line(
        {"unavailable": {"reason": "disabled"}})


def test_dry_run_needs_no_network(tmp_path):
    path = _write(tmp_path)
    assert cli.main(["dedupe", "--entries", str(path),
                     "--project-root", str(tmp_path), "--dry-run"]) == cli.EXIT_OK


def test_live_path_writes_candidates_and_note(tmp_path, monkeypatch):
    path = _write(tmp_path)
    out = tmp_path / "candidates.json"
    note = tmp_path / "note.md"

    def fake_ask(**kwargs):
        assert kwargs["surface"] == "deferred-dedupe"
        assert list(kwargs["questions"]) == ["same_work.DW-1.DW-2"]
        return {"ok": True,
                "answers": {"same_work.DW-1.DW-2": {"type": "noul", "noul": 0.91}},
                "model": "jev-test", "model_requested": "jev-1.14.0",
                "usage": {}, "request_sha256": "a" * 64,
                "state_sha256": "b" * 64, "elapsed_ms": 1,
                "prompt_version": q.PROMPT_VERSION, "state_truncated": False,
                "partial": False, "batches": 1}

    monkeypatch.setattr(cli.runtime, "ask", fake_ask)
    rc = cli.main(["dedupe", "--entries", str(path),
                   "--project-root", str(tmp_path),
                   "--out", str(out), "--note-out", str(note)])
    assert rc == cli.EXIT_OK
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema"] == "metodoloji.dedupe/v1"
    assert payload["candidates"] == [{"a": "DW-1", "b": "DW-2", "p": 0.91}]
    assert "DW-1 ↔ DW-2" in note.read_text(encoding="utf-8")


def test_unavailable_answer_exits_three(tmp_path, monkeypatch):
    path = _write(tmp_path)

    def fake_ask(**kwargs):
        return {"ok": False, "error": "disabled", "detail": "",
                "answers": {}, "model": None, "model_requested": "jev-1.14.0",
                "request_sha256": "a" * 64, "state_sha256": "b" * 64,
                "elapsed_ms": 1, "prompt_version": q.PROMPT_VERSION,
                "state_truncated": False, "partial": False, "batches": 0}

    monkeypatch.setattr(cli.runtime, "ask", fake_ask)
    assert cli.main(["dedupe", "--entries", str(path),
                     "--project-root", str(tmp_path)]) == cli.EXIT_UNAVAILABLE
