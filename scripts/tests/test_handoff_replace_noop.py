"""E-385: replacing a waiting handoff with the same note is a no-op.

The bench `scripts/bench/bench_handoff_replace_noop.py` is the measured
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


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def _waiting(root, channel="ux"):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == f"handoff.{channel}"]


def test_identical_replace_is_noop_and_keeps_signal(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "prd.acme", "x")
    bb.post_handoff(root, "ux", "prd.acme", "note")
    before = dict(_waiting(root)[0])
    n = _events(root)
    ack = bb.replace_handoff(root, "ux", "prd.acme", "note")
    assert ack["ok"] is True and ack["duplicate"] is True
    assert ack["replaced"] is False and ack["count"] == 0
    assert _events(root) == n
    after = _waiting(root)[0]
    assert after["id"] == before["id"]
    assert after["ts"] == before["ts"]
    assert after["text"] == before["text"]
    bb.rebuild(root)
    assert _waiting(root)[0]["text"] == "prd.acme: note"
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_mixed_channel_edits_only_the_differing_signal(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "prd.acme", "x")
    bb.post_handoff(root, "ux", "prd.acme", "one")
    bb.post_handoff(root, "ux", "prd.acme", "two")
    n = _events(root)
    ack = bb.replace_handoff(root, "ux", "prd.acme", "two")
    assert ack["replaced"] is True and ack["count"] == 1
    assert _events(root) == n + 1
    assert [a["text"] for a in _waiting(root)] == [
        "prd.acme: two", "prd.acme: two"]


def test_sender_only_correction_appends_and_repeats_are_noop(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "prd.acme", "x")
    bb.post_handoff(root, "ux", "prd.acme", "note")
    n = _events(root)
    ack = bb.replace_handoff(root, "ux", "prd.acme", "note",
                             sender="create-prd")
    assert ack["replaced"] is True and ack["count"] == 1
    assert _events(root) == n + 1
    assert _waiting(root)[0].get("sender") == "create-prd"
    n = _events(root)
    again = bb.replace_handoff(root, "ux", "prd.acme", "note",
                               sender="create-prd")
    assert again["duplicate"] is True
    assert _events(root) == n
