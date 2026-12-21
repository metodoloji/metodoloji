"""E-428: routed alerts use the per-channel text budget and dedupe the stored text.

The bench `scripts/bench/bench_routed_alert_channel_budget.py` is the measured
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

LONG_KEY = "K" * 200


def _alerts(root, channel):
    return [a for a in bb.read_board(root)["alerts"]
            if a.get("channel") == channel]


def _events(root, channel):
    return [e for e in bb.event_entries(bb.board_paths(root))
            if e.get("event") == "alert" and e.get("channel") == channel]


def test_non_handoff_routed_alert_event_and_alert_share_alert_budget(tmp_path):
    root = str(tmp_path)
    bb.subscribe(root, "w", "K*", channel="notes")
    for i in range(3):
        bb.write_key(root, LONG_KEY, f"v{i}")
    alerts = _alerts(root, "notes")
    events = _events(root, "notes")
    assert len(alerts) == 1 and len(events) == 1
    assert len(alerts[0]["text"]) == bb.MAX_ALERT_TEXT
    assert events[0]["text"] == alerts[0]["text"]
    assert len(bb.pending_alerts(root, "notes")) == 1


def test_mixed_channel_subscriptions_keep_their_own_budgets(tmp_path):
    root = str(tmp_path)
    bb.subscribe(root, "w", "K*", channel="notes")
    bb.subscribe(root, "w", "K*", channel="handoff.dev")
    bb.write_key(root, LONG_KEY, "v")
    notes_alerts, notes_events = _alerts(root, "notes"), _events(root, "notes")
    handoff_alerts = _alerts(root, "handoff.dev")
    handoff_events = _events(root, "handoff.dev")
    assert len(notes_alerts) == len(notes_events) == 1
    assert len(handoff_alerts) == len(handoff_events) == 1
    assert len(notes_alerts[0]["text"]) == bb.MAX_ALERT_TEXT
    assert notes_events[0]["text"] == notes_alerts[0]["text"]
    assert len(handoff_alerts[0]["text"]) == 221
    assert handoff_events[0]["text"] == handoff_alerts[0]["text"]


def test_routed_alert_replays_with_bounded_text_and_dedupes_after_snapshot_loss(tmp_path):
    root = str(tmp_path)
    bb.subscribe(root, "w", "K*", channel="notes")
    bb.write_key(root, LONG_KEY, "v1")
    before_alerts = _alerts(root, "notes")
    before_events = _events(root, "notes")
    pathlib.Path(bb.board_paths(root)["snapshot"]).unlink()
    replayed = _alerts(root, "notes")
    assert replayed[0]["text"] == before_alerts[0]["text"]
    assert before_events[0]["text"] == before_alerts[0]["text"]
    assert len(before_alerts[0]["text"]) == bb.MAX_ALERT_TEXT
    bb.write_key(root, LONG_KEY, "v2")
    assert len(_alerts(root, "notes")) == 1
    assert len(_events(root, "notes")) == 1
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
