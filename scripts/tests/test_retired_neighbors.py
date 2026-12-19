"""E-337: neighbors hide retired keys and give a retired node no neighborhood.

The bench `scripts/bench/bench_retired_neighbors.py` is the measured contract;
these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def test_retired_neighbor_is_excluded(tmp_path):
    bb.write_key(str(tmp_path), "decision.live", "live", type_="decision")
    bb.write_key(str(tmp_path), "decision.old", "old", type_="decision")
    bb.link(str(tmp_path), "decision.live", "decision.old", relation="related")
    bb.retire(str(tmp_path), "decision.old", reason="superseded")
    assert bb.neighbors(str(tmp_path), "decision.live") == []


def test_retired_node_has_no_neighbors(tmp_path):
    bb.write_key(str(tmp_path), "decision.live", "live", type_="decision")
    bb.write_key(str(tmp_path), "decision.old", "old", type_="decision")
    bb.link(str(tmp_path), "decision.old", "decision.live", relation="related")
    bb.retire(str(tmp_path), "decision.old", reason="superseded")
    assert bb.neighbors(str(tmp_path), "decision.old") == []


def test_active_neighbors_still_returned(tmp_path):
    bb.write_key(str(tmp_path), "decision.a", "a", type_="decision")
    bb.write_key(str(tmp_path), "decision.b", "b", type_="decision")
    bb.link(str(tmp_path), "decision.a", "decision.b", relation="related")
    assert [n["node"] for n in bb.neighbors(str(tmp_path), "decision.a")] == [
        "decision.b"]
