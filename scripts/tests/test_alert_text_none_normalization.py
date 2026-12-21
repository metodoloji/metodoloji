"""E-411: alert text treats None as blank and refuses it like empty text.

The bench `scripts/bench/bench_alert_text_none_normalization.py` is the
measured contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def test_none_and_blank_alert_text_are_refused_without_events(tmp_path):
    root = str(tmp_path)
    for text in (None, "", "   \t "):
        assert bb.post_alert(root, "session", "info", text) == {
            "ok": False, "error": "empty alert text"}
    assert bb.post_alert(root, "handoff.ux", "handoff", None) == {
        "ok": False, "error": "empty alert text"}
    board = bb.read_board(root)
    assert board["alerts"] == []
    assert board.get("witness", {}) == {}
    assert bb.event_entries(bb.board_paths(root)) == []


def test_alert_text_is_trimmed_capped_and_scalar_converted(tmp_path):
    root = str(tmp_path)
    ack = bb.post_alert(root, "session", "info", "  hello world  ")
    assert ack["ok"] is True
    assert [a["text"] for a in bb.read_board(root)["alerts"]] == ["hello world"]

    long_text = "  " + "a" * 250 + "  "
    assert bb.post_alert(root, "session", "info", long_text)["ok"] is True
    assert bb.read_board(root)["alerts"][-1]["text"] == "a" * 200

    handoff = "  " + "h" * 1200 + "  "
    assert bb.post_alert(root, "handoff.ux", "info", handoff)["ok"] is True
    assert bb.read_board(root)["alerts"][-1]["text"] == "h" * 1000

    assert bb.post_alert(root, "session", "info", 123)["ok"] is True
    assert bb.read_board(root)["alerts"][-1]["text"] == "123"


def test_none_text_leaves_existing_alerts_alone_and_replay_stays_in_sync(tmp_path):
    root = str(tmp_path)
    bb.post_alert(root, "session", "info", "hello")
    before = bb.read_board(root)["alerts"]
    assert bb.post_alert(root, "session", "info", None)["ok"] is False
    assert bb.read_board(root)["alerts"] == before

    bb.subscribe(root, "w", "E-*", channel="notes")
    bb.write_key(root, "E-1", "state")
    bb.post_alert(root, "handoff.ux", "handoff", "E-1: baton")
    bb.post_handoff(root, "review", "E-2", note="")
    board = bb.read_board(root)
    assert [(a["channel"], a["text"]) for a in board["alerts"]] == [
        ("session", "hello"),
        ("notes", "key 'E-1' updated (note)"),
        ("handoff.ux", "E-1: baton"),
        ("handoff.review", "E-2:"),
    ]
    bb.rebuild(root)
    rebuilt = bb.read_board(root)
    assert rebuilt["alerts"] == board["alerts"]
    assert rebuilt["subscriptions"] == board["subscriptions"]
    assert rebuilt["keys"] == board["keys"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
