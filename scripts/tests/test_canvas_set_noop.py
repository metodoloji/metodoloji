"""E-375: no-op canvas_set leaves updated fresh and routes no alert.

The bench `scripts/bench/bench_canvas_set_noop.py` is the measured contract;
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


def test_noop_canvas_set_keeps_updated_and_routes_no_alert(tmp_path):
    bb.canvas_create(str(tmp_path), "a", grid="8x8")
    bb.canvas_set(str(tmp_path), "a", "A1", "x")
    bb.subscribe(str(tmp_path), "w", "canvas:*", channel="notes")
    time.sleep(0.01)
    board = bb.read_board(str(tmp_path))
    canvas_ts = board["canvases"]["a"]["updated"]
    cell_ts = board["canvases"]["a"]["cells"]["A1"]["updated"]
    time.sleep(0.01)
    bb.canvas_set(str(tmp_path), "a", "A1", "x", kind="note", x=None, y=None)
    board = bb.read_board(str(tmp_path))
    assert board["canvases"]["a"]["updated"] == canvas_ts
    assert board["canvases"]["a"]["cells"]["A1"]["updated"] == cell_ts
    assert _canvas_alerts(tmp_path) == []
    bb.rebuild(str(tmp_path))
    board = bb.read_board(str(tmp_path))
    assert board["canvases"]["a"]["updated"] == canvas_ts
    assert board["canvases"]["a"]["cells"]["A1"]["updated"] == cell_ts


def test_canvas_set_missing_canvas_routes_no_alert(tmp_path):
    bb.subscribe(str(tmp_path), "w", "canvas:*", channel="notes")
    bb.canvas_set(str(tmp_path), "ghost", "A1", "x")
    assert _canvas_alerts(tmp_path) == []


def test_real_canvas_set_and_changed_kind_reassert_retired(tmp_path):
    bb.canvas_create(str(tmp_path), "m", grid="8x8")
    bb.canvas_set(str(tmp_path), "m", "A1", "x")
    bb.subscribe(str(tmp_path), "w", "canvas:*", channel="notes")
    bb.retire(str(tmp_path), "m", reason="old")
    time.sleep(0.01)
    before = bb.read_board(str(tmp_path))["canvases"]["m"]["updated"]
    bb.canvas_set(str(tmp_path), "m", "A1", "x", kind="decision")
    board = bb.read_board(str(tmp_path))
    assert "m" not in bb.retired_map(str(tmp_path))
    assert board["canvases"]["m"]["updated"] > before
    assert board["canvases"]["m"]["cells"]["A1"]["kind"] == "decision"
    assert len(_canvas_alerts(tmp_path)) == 1
