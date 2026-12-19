"""E-371: no-op canvas edits do not refresh updated or route false alerts.

The bench `scripts/bench/bench_canvas_noop_edit.py` is the measured contract;
these tests pin the same rule on the live engine.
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


def _canvas_alerts(root):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == "notes" and a.get("kind") == "canvas"]


def test_noop_canvas_edits_keep_updated_and_route_no_alert(tmp_path):
    bb.canvas_create(str(tmp_path), "a", grid="8x8")
    bb.subscribe(str(tmp_path), "w", "canvas:*", channel="notes")
    time.sleep(0.01)
    before = bb.read_board(str(tmp_path))["canvases"]["a"]["updated"]
    time.sleep(0.01)
    bb.canvas_remove(str(tmp_path), "a", "ZZ")
    bb.canvas_clear(str(tmp_path), "a")
    bb.canvas_resize(str(tmp_path), "a", "8x8")
    board = bb.read_board(str(tmp_path))
    assert board["canvases"]["a"]["updated"] == before
    assert _canvas_alerts(tmp_path) == []
    bb.rebuild(str(tmp_path))
    assert bb.read_board(str(tmp_path))["canvases"]["a"]["updated"] == before


def test_real_canvas_edits_refresh_updated_and_route(tmp_path):
    bb.canvas_create(str(tmp_path), "a", grid="8x8")
    bb.canvas_set(str(tmp_path), "a", "A1", "x")
    bb.subscribe(str(tmp_path), "w", "canvas:*", channel="notes")
    time.sleep(0.01)
    before = bb.read_board(str(tmp_path))["canvases"]["a"]["updated"]
    bb.canvas_remove(str(tmp_path), "a", "A1")
    assert bb.read_board(str(tmp_path))["canvases"]["a"]["updated"] > before
    assert len(_canvas_alerts(tmp_path)) == 1
    time.sleep(0.01)
    t0 = bb.read_board(str(tmp_path))["canvases"]["a"]["updated"]
    bb.canvas_resize(str(tmp_path), "a", "10x10")
    assert bb.read_board(str(tmp_path))["canvases"]["a"]["updated"] > t0
    assert bb.read_canvas(str(tmp_path), "a")["grid"] == [10, 10]
