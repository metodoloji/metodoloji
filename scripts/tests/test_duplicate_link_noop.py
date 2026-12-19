"""E-376: a duplicate link is a no-op that routes no alert.

The bench `scripts/bench/bench_duplicate_link_noop.py` is the measured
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


def _link_alerts(root):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == "notes" and a.get("kind") == "link"]


def test_duplicate_link_after_consume_routes_no_alert(tmp_path):
    bb.write_key(str(tmp_path), "a", "v")
    bb.write_key(str(tmp_path), "b", "v")
    bb.subscribe(str(tmp_path), "w", "b", channel="notes")
    bb.link(str(tmp_path), "a", "b", "relates")
    assert len(_link_alerts(tmp_path)) == 1
    bb.consume_alerts(str(tmp_path), "notes")
    ack = bb.link(str(tmp_path), "a", "b", "relates")
    assert ack["ok"] is True and ack.get("duplicate") is True
    assert _link_alerts(tmp_path) == []
    assert len(bb.read_board(str(tmp_path))["links"]) == 1
    assert bb.doctor(str(tmp_path))["checks"]["drift"]["in_sync"] is True


def test_distinct_relation_and_late_subscriber_behavior(tmp_path):
    bb.write_key(str(tmp_path), "a", "v")
    bb.write_key(str(tmp_path), "b", "v")
    bb.link(str(tmp_path), "a", "b", "relates")
    bb.subscribe(str(tmp_path), "w", "b", channel="notes")
    bb.link(str(tmp_path), "a", "b", "relates")
    assert _link_alerts(tmp_path) == []
    bb.link(str(tmp_path), "a", "b", "informs")
    assert len(_link_alerts(tmp_path)) == 1
    assert len(bb.read_board(str(tmp_path))["links"]) == 2
