"""E-363: graph plane treats a retired canvas as withdrawn like a retired key.

The bench `scripts/bench/bench_retired_canvas_graph.py` is the measured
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


def test_link_to_retired_canvas_is_refused(tmp_path):
    bb.write_key(str(tmp_path), "prd.acme", "v")
    bb.canvas_create(str(tmp_path), "m")
    bb.retire(str(tmp_path), "m", reason="done")
    assert bb.link(str(tmp_path), "prd.acme", "canvas:m")["ok"] is False
    assert bb.link(str(tmp_path), "canvas:m", "prd.acme")["ok"] is False
    assert bb.read_board(str(tmp_path))["links"] == []


def test_retired_canvas_is_not_a_live_neighbor_or_connected_node(tmp_path):
    bb.write_key(str(tmp_path), "prd.acme", "v", hot=True)
    bb.canvas_create(str(tmp_path), "m", focus=True)
    bb.retire(str(tmp_path), "m", reason="done")
    assert bb.neighbors(str(tmp_path), "prd.acme") == []
    assert bb.neighbors(str(tmp_path), "canvas:m") == []
    assert "canvas:m" in bb.doctor(str(tmp_path))["checks"]["graph"]["orphans"]


def test_active_canvas_link_neighbor_and_no_orphan(tmp_path):
    bb.write_key(str(tmp_path), "prd.acme", "v")
    bb.canvas_create(str(tmp_path), "live")
    assert bb.link(str(tmp_path), "prd.acme", "canvas:live")["ok"] is True
    assert any(n["node"] == "canvas:live"
               for n in bb.neighbors(str(tmp_path), "prd.acme"))
    assert bb.doctor(str(tmp_path))["checks"]["graph"]["orphans"] == []
