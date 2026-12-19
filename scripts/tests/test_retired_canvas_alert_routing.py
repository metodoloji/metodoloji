"""E-368: no-op canvas_remove on a retired canvas routes no live alert.

The bench `scripts/bench/bench_retired_canvas_alert_routing.py` is the measured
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


def _canvas_alerts(root):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == "notes" and a.get("kind") == "canvas"]


def test_noop_remove_on_retired_canvas_routes_no_alert(tmp_path):
    bb.canvas_create(str(tmp_path), "m", grid="8x8")
    bb.canvas_set(str(tmp_path), "m", "A1", "x")
    bb.subscribe(str(tmp_path), "w", "canvas:*", channel="notes")
    bb.retire(str(tmp_path), "m", reason="old")
    bb.canvas_remove(str(tmp_path), "m", "ZZ")
    assert "m" in bb.retired_map(str(tmp_path))
    assert _canvas_alerts(tmp_path) == []
    bb.rebuild(str(tmp_path))
    assert "m" in bb.retired_map(str(tmp_path))
    assert _canvas_alerts(tmp_path) == []


def test_real_remove_on_retired_canvas_reasserts_and_routes(tmp_path):
    bb.canvas_create(str(tmp_path), "m", grid="8x8")
    bb.canvas_set(str(tmp_path), "m", "A1", "x")
    bb.subscribe(str(tmp_path), "w", "canvas:*", channel="notes")
    bb.retire(str(tmp_path), "m", reason="old")
    bb.canvas_remove(str(tmp_path), "m", "A1")
    assert "m" not in bb.retired_map(str(tmp_path))
    assert len(_canvas_alerts(tmp_path)) == 1
