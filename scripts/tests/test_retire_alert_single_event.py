"""E-390: retiring an alert by id appends one retire event with the caller's reason.

The bench `scripts/bench/bench_retire_alert_single_event.py` is the measured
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
    return [e for e in bb.event_entries(bb.board_paths(str(root)))
            if e.get("event") == "retire"]


def test_retire_alert_by_id_appends_one_event_with_reason(tmp_path):
    root = str(tmp_path)
    ack = bb.post_alert(root, "session", "info", "hello")
    before_markers = dict(bb.retired_map(root))
    out = bb.retire(root, ack["id"], reason="by id")
    assert out["ok"] is True and out["signals"] == 1
    events = _retire_events(root)
    assert len(events) == 1
    assert events[0]["target"] == ack["id"]
    assert events[0]["reason"] == "by id"
    marker = bb.retired_map(root)[ack["id"]]
    assert marker["reason"] == "by id"
    assert marker["ts"] == events[0]["ts"]
    assert ack["id"] not in before_markers
    bb.rebuild(root)
    assert bb.retired_map(root)[ack["id"]]["reason"] == "by id"
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_retire_handoff_alert_by_id_drops_ledger_and_stays_withdrawn(tmp_path):
    root = str(tmp_path)
    bb.post_handoff(root, "ux", "a", "note")
    alert = [a for a in bb.read_board(root)["alerts"]
             if a.get("kind") == "handoff"][0]
    mark = len(bb.event_entries(bb.board_paths(root)))
    out = bb.retire(root, alert["id"], reason="withdrawn")
    new = bb.event_entries(bb.board_paths(root))[mark:]
    retires = [e for e in new if e.get("event") == "retire"]
    assert out["signals"] == 1 and len(retires) == 1
    assert bb.pending_handoffs(root, "ux") == []
    assert bb.pending_alerts(root, "handoff.ux") == []
    assert "ux" not in (bb.read_board(root).get("open_handoffs") or {})
    stored = [a for a in bb.read_board(root)["alerts"]
              if a.get("id") == alert["id"]][0]
    assert stored["text"] == alert["text"] and stored["ts"] == alert["ts"]


def test_key_and_channel_retire_keep_expansion_and_repeat_is_noop(tmp_path):
    root = str(tmp_path)
    bb.post_handoff(root, "ux", "a", "one")
    bb.post_handoff(root, "ux", "a", "two")
    out = bb.retire(root, "a", reason="superseded")
    assert out["signals"] == 2
    events = _retire_events(root)
    assert len(events) == 3
    assert events[0]["target"] == "a"
    assert events[0]["reason"] == "superseded"
    assert all(e["target"] == "a" or e["reason"] == "retired with a"
               for e in events[1:])
    assert bb.pending_handoffs(root, "ux") == []
    marker = bb.retired_map(root)["a"]
    n = len(bb.event_entries(bb.board_paths(root)))
    again = bb.retire(root, "a", reason="again")
    assert again.get("duplicate") is True
    assert len(bb.event_entries(bb.board_paths(root))) == n
    assert bb.retired_map(root)["a"] == marker
