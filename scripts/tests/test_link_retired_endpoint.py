"""E-345: link refuses a retired endpoint.

The bench `scripts/bench/bench_link_retired_endpoint.py` is the measured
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


def test_link_refuses_retired_endpoint(tmp_path):
    bb.write_key(str(tmp_path), "decision.live", "live", type_="decision")
    bb.write_key(str(tmp_path), "decision.old", "old", type_="decision")
    bb.retire(str(tmp_path), "decision.old", reason="superseded")
    ack = bb.link(str(tmp_path), "decision.live", "decision.old")
    assert ack["ok"] is False
    assert bb.read_board(str(tmp_path))["links"] == []


def test_link_to_forward_node_still_works(tmp_path):
    bb.write_key(str(tmp_path), "decision.live", "live", type_="decision")
    ack = bb.link(str(tmp_path), "decision.live", "story.forward")
    assert ack["ok"] is True
    assert len(bb.read_board(str(tmp_path))["links"]) == 1
