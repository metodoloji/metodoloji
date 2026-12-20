"""E-404: the neighbors relation filter caps like the stored relation.

The bench `scripts/bench/bench_relation_filter_cap.py` is the measured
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


def test_overlong_relation_filter_matches_stored_capped_relation(tmp_path):
    root = str(tmp_path)
    long = "r" * 60
    cap = "r" * 50
    bb.link(root, "a", "b", relation=long)
    assert bb.read_board(root)["links"][0]["relation"] == cap
    expected = [{"node": "b", "relation": cap, "direction": "out"}]
    assert bb.neighbors(root, "a", relation=cap) == expected
    assert bb.neighbors(root, "a", relation=long) == expected
    assert bb.neighbors(root, "a", relation="  " + long + "  ") == expected


def test_overlong_filter_selects_only_matching_relation(tmp_path):
    root = str(tmp_path)
    bb.link(root, "a", "b", relation="r" * 60)
    bb.link(root, "a", "c", relation="blocks")
    assert [n["node"] for n in bb.neighbors(root, "a", relation="r" * 60)] == ["b"]
    assert bb.neighbors(root, "a", relation="s" * 60) == []


def test_blank_filter_and_retired_nodes_preserved(tmp_path):
    root = str(tmp_path)
    bb.link(root, "a", "b", relation="r" * 60)
    bb.link(root, "a", "c", relation="blocks")
    assert sorted(n["node"] for n in bb.neighbors(root, "a", relation="   ")) == ["b", "c"]
    bb.link(root, "a", "old", relation="r" * 60)
    bb.retire(root, "old", reason="done")
    assert [n["node"] for n in bb.neighbors(root, "a", relation="r" * 60)] == ["b"]


def test_unlink_overlong_relation_removes_capped_edge(tmp_path):
    root = str(tmp_path)
    long = "r" * 60
    bb.link(root, "x", "y", relation=long)
    assert bb.unlink(root, "x", "y", relation=long) == {"ok": True, "removed": 1}
    assert bb.neighbors(root, "x", relation=long) == []
    bb.rebuild(root)
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
