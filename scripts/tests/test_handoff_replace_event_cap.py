"""E-422: replace_handoff caps the alert-edit event text to the handoff budget.

The bench `scripts/bench/bench_handoff_replace_event_cap.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def _events(root, kind=None):
    rows = bb.event_entries(bb.board_paths(root))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def _expected(note):
    return f"story.1-1: {note}"[:bb.MAX_HANDOFF_TEXT]


def test_overlong_replace_caps_event_payload_and_board(tmp_path):
    root = str(tmp_path)
    bb.post_handoff(root, "dev", "story.1-1", "old note")
    old = bb.read_board(root)["alerts"][0]
    note = "long" + "x" * (bb.MAX_HANDOFF_TEXT + 500)
    ack = bb.replace_handoff(root, "dev", "story.1-1", note)
    assert ack["ok"] is True and ack["replaced"] is True
    edits = _events(root, "alert-edit")
    assert len(edits) == 1
    assert edits[0]["text"] == _expected(note)
    assert len(edits[0]["text"]) == bb.MAX_HANDOFF_TEXT
    alert = bb.read_board(root)["alerts"][0]
    assert alert["text"] == edits[0]["text"]
    assert alert["id"] == old["id"] and alert["ts"] == old["ts"]
    before = len(_events(root))
    again = bb.replace_handoff(root, "dev", "story.1-1", note)
    assert again["replaced"] is False and again["duplicate"] is True
    assert len(_events(root)) == before
    other = "two" + "y" * (bb.MAX_HANDOFF_TEXT + 100)
    assert bb.replace_handoff(root, "dev", "story.1-1", other)["replaced"] is True
    edits = _events(root, "alert-edit")
    assert len(edits) == 2
    assert edits[1]["text"] == _expected(other)
    assert len(edits[1]["text"]) == bb.MAX_HANDOFF_TEXT
    board = bb.read_board(root)
    bb.rebuild(root)
    rebuilt = bb.read_board(root)
    assert rebuilt["alerts"] == board["alerts"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_short_and_exact_notes_stay_unchanged_and_retired_still_refused(tmp_path):
    root = str(tmp_path)
    bb.post_handoff(root, "dev", "story.1-1", "old")
    exact_note = "e" * (bb.MAX_HANDOFF_TEXT - len("story.1-1: "))
    bb.replace_handoff(root, "dev", "story.1-1", exact_note)
    edit = _events(root, "alert-edit")[-1]
    assert edit["text"] == f"story.1-1: {exact_note}"
    bb.replace_handoff(root, "dev", "story.1-1", "short note")
    edit = _events(root, "alert-edit")[-1]
    assert edit["text"] == "story.1-1: short note"
    marker = bb.read_board(root)["alerts"][0]["id"]
    bb.retire(root, marker, reason="withdrawn")
    before = len(_events(root))
    ack = bb.replace_handoff(root, "dev", "story.1-1", "changed")
    assert ack["ok"] is False and ack["retired"] is True
    assert len(_events(root)) == before
    fresh = "fresh" + "z" * (bb.MAX_HANDOFF_TEXT + 50)
    ack = bb.replace_handoff(root, "qa", "story.1-9", fresh)
    assert ack["ok"] is True and ack["replaced"] is False
    alert = [a for a in bb.read_board(root)["alerts"]
             if a["channel"] == "handoff.qa"][0]
    assert alert["text"] == f"story.1-9: {fresh}"[:bb.MAX_HANDOFF_TEXT]
    assert len(alert["text"]) == bb.MAX_HANDOFF_TEXT
