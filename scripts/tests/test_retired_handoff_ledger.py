"""E-359: retiring a hand-off signal withdraws it from the open-handoff ledger.

The bench `scripts/bench/bench_retired_handoff_ledger.py` is the measured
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


def test_retiring_handoff_by_id_is_not_tallied_on_consume(tmp_path):
    bb.write_key(str(tmp_path), "prd.acme", "ready", type_="state")
    ack = bb.post_handoff(str(tmp_path), "code-review", "prd.acme", "draft")
    bb.retire(str(tmp_path), ack["id"], reason="withdrawn")
    assert bb.read_board(str(tmp_path)).get("open_handoffs") == {}
    assert bb.consume_alerts(str(tmp_path), "handoff.code-review") == []
    assert bb.read_board(str(tmp_path)).get("consumed") == {}
    assert int(next(r for r in bb.chain_health(str(tmp_path))["chain"]
                    if r["to"] == "code-review")["consumed"]) == 0


def test_retiring_channel_or_cited_key_clears_open_ledger(tmp_path):
    bb.write_key(str(tmp_path), "prd.acme", "ready", type_="state")
    bb.post_handoff(str(tmp_path), "code-review", "prd.acme", "draft")
    bb.retire(str(tmp_path), "handoff.code-review", reason="done")
    assert bb.read_board(str(tmp_path)).get("open_handoffs") == {}

    bb.write_key(str(tmp_path), "prd.beta", "ready", type_="state")
    bb.post_handoff(str(tmp_path), "ux", "prd.beta", "draft")
    bb.retire(str(tmp_path), "prd.beta", reason="superseded")
    assert bb.read_board(str(tmp_path)).get("open_handoffs") == {}


def test_active_handoff_still_tallies_one_and_mixed_retire_keeps_live(tmp_path):
    bb.write_key(str(tmp_path), "prd.acme", "ready", type_="state")
    bb.write_key(str(tmp_path), "prd.beta", "ready", type_="state")
    old = bb.post_handoff(str(tmp_path), "code-review", "prd.acme", "old")
    bb.post_handoff(str(tmp_path), "code-review", "prd.beta", "live")
    bb.retire(str(tmp_path), old["id"], reason="withdrawn")
    taken = bb.consume_alerts(str(tmp_path), "handoff.code-review")
    assert [a["text"] for a in taken] == ["prd.beta: live"]
    board = bb.read_board(str(tmp_path))
    total = sum(int(v.get("code-review", 0))
                for v in (board.get("consumed") or {}).values())
    assert total == 1
