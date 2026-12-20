"""E-397: the neighbors relation filter normalizes like the stored relation.

The bench `scripts/bench/bench_neighbors_relation_filter.py` is the measured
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


def test_padded_relation_filter_matches_stored_edge(tmp_path):
    root = str(tmp_path)
    bb.link(root, "a", "b", "  owns  ")
    assert bb.read_board(root)["links"][0]["relation"] == "owns"
    assert bb.neighbors(root, "a", relation="  owns  ") == [
        {"node": "b", "relation": "owns", "direction": "out"}]


def test_blank_relation_filter_acts_like_omitted(tmp_path):
    root = str(tmp_path)
    bb.link(root, "a", "b", "owns")
    bb.link(root, "a", "c", "blocks")
    omitted = bb.neighbors(root, "a")
    assert bb.neighbors(root, "a", relation="") == omitted
    assert bb.neighbors(root, "a", relation="   ") == omitted


def test_exact_filter_and_directions_preserved(tmp_path):
    root = str(tmp_path)
    bb.link(root, "a", "b", "owns")
    bb.link(root, "c", "a", "blocks")
    assert [n["node"] for n in bb.neighbors(root, "a", relation="owns")] == ["b"]
    assert bb.neighbors(root, "a", relation=" blocks ") == [
        {"node": "c", "relation": "blocks", "direction": "in"}]


def test_retired_nodes_and_neighbors_stay_hidden(tmp_path):
    root = str(tmp_path)
    bb.link(root, "a", "b", "owns")
    bb.link(root, "a", "old", "owns")
    bb.retire(root, "old", reason="done")
    bb.link(root, "dead", "b", "owns")
    bb.retire(root, "dead", reason="done")
    assert bb.neighbors(root, "dead") == []
    assert [n["node"] for n in bb.neighbors(root, "a", relation="   ")] == ["b"]
    assert [n["node"] for n in bb.neighbors(root, "  a  ", relation="  owns  ")] == ["b"]
    assert bb.neighbors(root, "  dead  ", relation="  owns  ") == []
