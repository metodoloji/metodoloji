"""E-356: retired channels refuse subscriptions and receive no routed alerts.

The bench `scripts/bench/bench_retired_channel_routing.py` is the measured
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


def test_subscribe_to_retired_channel_is_refused(tmp_path):
    bb.retire(str(tmp_path), "stop", reason="done")
    ack = bb.subscribe(str(tmp_path), "w", "notes*", channel="stop")
    assert ack["ok"] is False and ack["retired"] is True
    assert bb.read_board(str(tmp_path))["subscriptions"] == []


def test_routing_skips_retired_channel_after_subscribe(tmp_path):
    bb.subscribe(str(tmp_path), "w", "notes*", channel="stop")
    bb.retire(str(tmp_path), "stop", reason="done")
    bb.write_key(str(tmp_path), "notes1", "x")
    assert [a for a in bb.read_board(str(tmp_path))["alerts"]
            if a.get("channel") == "stop"] == []


def test_active_channel_subscription_and_unsubscribe_still_work(tmp_path):
    first = bb.subscribe(str(tmp_path), "w", "notes*", channel="stop")
    second = bb.subscribe(str(tmp_path), "w", "notes*", channel="stop")
    assert first["created"] is True and second["created"] is False
    bb.write_key(str(tmp_path), "notes1", "x")
    assert len(bb.pending_alerts(str(tmp_path), "stop")) == 1
    # E-369: retiring a channel withdraws its subscriptions, so test the active
    # unsubscribe path before retiring, then pin the retire-withdrawn state.
    removed = bb.unsubscribe(str(tmp_path), "w", "notes*", channel="stop")
    assert removed["removed"] == 1
    bb.retire(str(tmp_path), "stop", reason="done")
    assert bb.unsubscribe(str(tmp_path), "w", "notes*", channel="stop")["removed"] == 0
