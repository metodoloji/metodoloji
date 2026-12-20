"""E-402: unsubscribe normalizes a provided channel like subscribe stores it.

The bench `scripts/bench/bench_unsubscribe_channel_normalization.py` is the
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


def _channels(root):
    return sorted(s["channel"] for s in bb.read_board(str(root))["subscriptions"])


def test_blank_channel_unsubscribe_targets_session_only(tmp_path):
    root = str(tmp_path)
    for ch in ("session", "notes", "stop"):
        bb.subscribe(root, "w", "k*", channel=ch)
    assert bb.unsubscribe(root, "w", "k*", channel="   ") == {
        "ok": True, "removed": 1}
    assert _channels(root) == ["notes", "stop"]
    assert bb.unsubscribe(root, "w", "k*", channel="") == {
        "ok": True, "removed": 0}
    assert _channels(root) == ["notes", "stop"]


def test_padded_channel_unsubscribe_trims_and_replays(tmp_path):
    root = str(tmp_path)
    bb.subscribe(root, "w", "k*", channel="notes")
    bb.subscribe(root, "w", "k*", channel="stop")
    n = len(bb.event_entries(bb.board_paths(root)))
    assert bb.unsubscribe(root, "w", "k*", channel="  notes  ") == {
        "ok": True, "removed": 1}
    entries = bb.event_entries(bb.board_paths(root))[n:]
    assert entries[-1]["event"] == "unsubscribe"
    assert entries[-1]["channel"] == "notes"
    bb.rebuild(root)
    assert _channels(root) == ["stop"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_omitted_channel_still_clears_every_channel(tmp_path):
    root = str(tmp_path)
    for ch in ("session", "stop"):
        bb.subscribe(root, "w", "k*", channel=ch)
    assert bb.unsubscribe(root, "w", "k*") == {"ok": True, "removed": 2}
    assert bb.read_board(root)["subscriptions"] == []
