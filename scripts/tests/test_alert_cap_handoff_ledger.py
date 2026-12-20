"""E-380: alert cap eviction drops the evicted hand-off from the open ledger.

The bench `scripts/bench/bench_alert_cap_handoff_ledger.py` is the measured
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

RECEIVER = "check-implementation-readiness"
SENDER = "research-experiment"


def test_cap_evicted_handoff_is_not_tallied_on_consume(tmp_path, monkeypatch):
    monkeypatch.setattr(bb, "MAX_ALERTS", 4)
    root = str(tmp_path)
    bb.post_handoff(root, RECEIVER, "E-001", "old note", sender=SENDER)
    for i in range(4):
        bb.post_alert(root, "session", "info", f"noise {i}")
    assert bb.read_board(root).get("open_handoffs") == {}
    assert not any(a.get("kind") == "handoff"
                   for a in bb.read_board(root)["alerts"])
    bb.post_handoff(root, RECEIVER, "E-002", "fresh note", sender=SENDER)
    out = bb.consume_alerts(root, f"handoff.{RECEIVER}")
    assert len(out) == 1 and "fresh note" in out[0]["text"]
    assert bb.read_board(root)["consumed"] == {SENDER: {RECEIVER: 1}}


def test_cap_evicted_handoff_after_rebuild_and_metadata_drop(tmp_path, monkeypatch):
    monkeypatch.setattr(bb, "MAX_ALERTS", 4)
    root = str(tmp_path)
    meta = bb.post_alert(root, "session", "info", "meta")
    mid = meta["id"]
    bb.retire(root, mid, reason="old")
    bb.post_handoff(root, RECEIVER, "E-001", "fresh note", sender=SENDER)
    for i in range(2):
        bb.post_alert(root, "session", "info", f"flood {i}")
    assert mid not in bb.retired_map(root)
    assert len(bb.read_board(root)["open_handoffs"][RECEIVER]) == 1
    bb.rebuild(root)
    bb.consume_alerts(root, f"handoff.{RECEIVER}")
    assert bb.read_board(root)["consumed"] == {SENDER: {RECEIVER: 1}}
