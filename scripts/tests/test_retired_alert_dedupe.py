"""E-358: a retired alert does not block a new identical alert through dedupe.

The bench `scripts/bench/bench_retired_alert_dedupe.py` is the measured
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


def test_retired_dedup_alert_does_not_block_repost(tmp_path):
    ack = bb.post_alert(str(tmp_path), "session", "witness_stale", "same text")
    bb.retire(str(tmp_path), ack["id"], reason="withdrawn")
    again = bb.post_alert(str(tmp_path), "session", "witness_stale", "same text")
    assert again["ok"] is True and again.get("duplicate") is not True
    live = [a for a in bb.pending_alerts(str(tmp_path), "session")
            if a.get("kind") == "witness_stale"]
    assert [a["text"] for a in live] == ["same text"]


def test_retired_routed_alert_does_not_block_rerouting(tmp_path):
    bb.subscribe(str(tmp_path), "w", "notes*", channel="stop")
    bb.write_key(str(tmp_path), "notes1", "a")
    routed = [a for a in bb.read_board(str(tmp_path))["alerts"]
              if a.get("channel") == "stop"]
    bb.retire(str(tmp_path), routed[0]["id"], reason="seen")
    bb.write_key(str(tmp_path), "notes1", "b")
    live = [a for a in bb.pending_alerts(str(tmp_path), "stop")
            if a.get("kind") == "update"]
    assert len(live) == 1


def test_active_duplicates_still_block(tmp_path):
    first = bb.post_alert(str(tmp_path), "session", "witness_stale", "same text")
    second = bb.post_alert(str(tmp_path), "session", "witness_stale", "same text")
    assert second.get("duplicate") is True
    stored = [a for a in bb.read_board(str(tmp_path))["alerts"]
              if a.get("channel") == "session"
              and a.get("kind") == "witness_stale"]
    assert len(stored) == 1 and stored[0]["id"] == first["id"]
