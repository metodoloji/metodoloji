"""E-360: expired hand-off TTL cleanup withdraws its open-handoff ledger entry.

The bench `scripts/bench/bench_expired_handoff_ledger.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys
import time

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def _age_last_handoff(root, receiver, old_ts):
    board = bb.read_board(str(root))
    for alert in reversed(board["alerts"]):
        if alert.get("kind") == "handoff" and alert.get(
                "channel") == f"handoff.{receiver}":
            alert["ts"] = old_ts
            break
    entries = (board.get("open_handoffs") or {}).get(receiver) or []
    if entries:
        entries[-1][1] = old_ts
    bb._write_snapshot_atomic(bb.board_paths(str(root)), board)


def test_expired_handoff_is_not_tallied_with_fresh_handoff(tmp_path):
    old_ts = time.time() - 90000
    bb.write_key(str(tmp_path), "prd.acme", "ready", type_="state")
    bb.post_handoff(str(tmp_path), "ux", "prd.acme", "old")
    _age_last_handoff(tmp_path, "ux", old_ts)
    bb.write_key(str(tmp_path), "prd.beta", "ready", type_="state")
    bb.post_handoff(str(tmp_path), "ux", "prd.beta", "new")
    taken = bb.consume_alerts(str(tmp_path), "handoff.ux")
    assert [a["text"] for a in taken] == ["prd.beta: new"]
    board = bb.read_board(str(tmp_path))
    total = sum(int(v.get("ux", 0))
                for v in (board.get("consumed") or {}).values())
    assert total == 1


def test_expired_alone_drops_from_ledger_on_cleanup(tmp_path):
    old_ts = time.time() - 90000
    bb.write_key(str(tmp_path), "prd.acme", "ready", type_="state")
    bb.post_handoff(str(tmp_path), "ux", "prd.acme", "old")
    _age_last_handoff(tmp_path, "ux", old_ts)
    bb.write_key(str(tmp_path), "trigger", "1")
    board = bb.read_board(str(tmp_path))
    assert board.get("open_handoffs") == {}
    assert [a for a in board["alerts"]
            if a.get("channel") == "handoff.ux"] == []


def test_fresh_handoffs_still_tally(tmp_path):
    bb.write_key(str(tmp_path), "prd.acme", "ready", type_="state")
    bb.write_key(str(tmp_path), "prd.beta", "ready", type_="state")
    bb.post_handoff(str(tmp_path), "ux", "prd.acme", "one")
    bb.post_handoff(str(tmp_path), "ux", "prd.beta", "two")
    bb.consume_alerts(str(tmp_path), "handoff.ux")
    board = bb.read_board(str(tmp_path))
    total = sum(int(v.get("ux", 0))
                for v in (board.get("consumed") or {}).values())
    assert total == 2
