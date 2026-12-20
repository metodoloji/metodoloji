"""E-406: retirement reasons normalize like the rest of the write plane.

The bench `scripts/bench/bench_retire_reason_normalization.py` is the measured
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


def _retire_events(root):
    return [e for e in bb.event_entries(bb.board_paths(root))
            if e.get("event") == "retire"]


def test_retire_padded_and_blank_reason_normalized(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    out = bb.retire(root, "k", reason="  superseded  ")
    assert out["reason"] == "superseded"
    assert _retire_events(root)[0]["reason"] == "superseded"
    assert bb.retired_map(root)["k"]["reason"] == "superseded"
    alert = [a for a in bb.read_board(root)["alerts"]
             if a.get("kind") == "retired"][-1]
    assert alert["text"].endswith(": superseded")
    assert ":  " not in alert["text"]

    bb.write_key(root, "j", "v")
    blank = bb.retire(root, "j", reason="   ")
    assert blank["reason"] == ""
    assert bb.retired_map(root)["j"]["reason"] == ""
    alert = [a for a in bb.read_board(root)["alerts"]
             if a.get("kind") == "retired"][-1]
    assert alert["text"].endswith("no longer apply")
    assert ":" not in alert["text"]


def test_retire_none_and_overlong_reason_normalizes(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "a", "v")
    none = bb.retire(root, "a", reason=None)
    assert none["reason"] == ""
    assert bb.retired_map(root)["a"]["reason"] == ""

    bb.write_key(root, "b", "v")
    long_out = bb.retire(root, "b", reason="  " + "z" * 260 + "  ")
    assert long_out["reason"] == "z" * bb.MAX_ALERT_TEXT
    assert bb.retired_map(root)["b"]["reason"] == "z" * bb.MAX_ALERT_TEXT


def test_retire_source_expansion_and_duplicate_reason(tmp_path):
    root = str(tmp_path)
    bb.post_handoff(root, "ux", "a", "one")
    bb.post_handoff(root, "dev", "a", "two")
    out = bb.retire(root, "a", reason="  superseded by b  ")
    assert out["signals"] == 2 and out["reason"] == "superseded by b"
    events = _retire_events(root)
    assert len(events) == 3
    assert [e for e in events if e["target"] == "a"][0]["reason"] == "superseded by b"
    assert len([e for e in events if e["target"] != "a"
                and e["reason"] == "retired with a"]) == 2
    assert bb.pending_handoffs(root, "ux") == []
    assert bb.pending_handoffs(root, "dev") == []

    bb.write_key(root, "k", "v")
    bb.retire(root, "k", reason="original")
    count = len(bb.event_entries(bb.board_paths(root)))
    again = bb.retire(root, "k", reason="  again  ")
    assert again["duplicate"] is True and again["reason"] == "again"
    assert len(bb.event_entries(bb.board_paths(root))) == count
    assert bb.retired_map(root)["k"]["reason"] == "original"


def test_retire_exact_reason_hot_channel_and_drift_preserved(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "h", "hv")
    bb.set_hot(root, "h")
    bb.subscribe(root, "w", "k*", channel="notes")
    out = bb.retire(root, "h", reason="done")
    assert out["reason"] == "done"
    assert bb.read_board(root)["hot"] is None
    assert bb.retire(root, "notes", reason="closed")["reason"] == "closed"
    assert bb.read_board(root)["subscriptions"] == []
    count = len(bb.event_entries(bb.board_paths(root)))
    bb.rebuild(root)
    assert len(bb.event_entries(bb.board_paths(root))) == count
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
