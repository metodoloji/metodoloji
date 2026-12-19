"""E-369: retiring a channel withdraws the subscriptions that deliver to it.

The bench `scripts/bench/bench_retired_channel_subscriptions.py` is the measured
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


def test_retiring_channel_withdraws_its_subscriptions_and_replays(tmp_path):
    bb.write_key(str(tmp_path), "k", "v")
    bb.subscribe(str(tmp_path), "w1", "k", channel="notes")
    bb.subscribe(str(tmp_path), "w2", "k", channel="notes")
    bb.subscribe(str(tmp_path), "w3", "k", channel="other")
    bb.retire(str(tmp_path), "notes", reason="stop")
    board = bb.read_board(str(tmp_path))
    assert [s["channel"] for s in board["subscriptions"]] == ["other"]
    assert bb.stats(str(tmp_path))["subscriptions"] == 1
    assert bb.compact_context(str(tmp_path))["subscriptions"] == 1
    bb.rebuild(str(tmp_path))
    assert [s["channel"] for s in bb.read_board(str(tmp_path))["subscriptions"]] == ["other"]


def test_retiring_key_or_canvas_keeps_subscriptions(tmp_path):
    bb.write_key(str(tmp_path), "k", "v")
    bb.canvas_create(str(tmp_path), "m")
    bb.subscribe(str(tmp_path), "w", "k", channel="notes")
    bb.retire(str(tmp_path), "k", reason="key done")
    bb.retire(str(tmp_path), "m", reason="canvas done")
    assert len(bb.read_board(str(tmp_path))["subscriptions"]) == 1
    bb.write_key(str(tmp_path), "k", "v2")
    assert len([a for a in bb.read_board(str(tmp_path))["alerts"]
                if a.get("channel") == "notes" and a.get("kind") == "update"]) == 1
