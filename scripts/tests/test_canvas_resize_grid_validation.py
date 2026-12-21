"""E-413: canvas resize refuses an invalid or missing grid.

The bench `scripts/bench/bench_canvas_resize_grid_validation.py` is the
measured contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def _resize_events(root):
    return [e for e in bb.event_entries(bb.board_paths(root))
            if e.get("event") == "canvas_resize"]


def test_invalid_missing_and_blank_grid_are_refused(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c", grid="4x4")
    error = {"ok": False, "error": "canvas-resize needs a valid --grid WxH"}
    for grid in ("bogus", None, "", "   "):
        assert bb.canvas_resize(root, "c", grid) == error
    assert bb.read_board(root)["canvases"]["c"]["grid"] == [4, 4]
    assert _resize_events(root) == []


def test_valid_grids_parse_clamp_and_preserve_cells(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c", grid="4x4")
    bb.canvas_set(root, "c", "a", "A", kind="decision")
    assert bb.canvas_resize(root, "c", " 6x3 ") == {
        "ok": True, "canvas": "c", "grid": [6, 3]}
    assert bb.canvas_resize(root, "c", " 8X2 ")["grid"] == [8, 2]
    assert bb.canvas_resize(root, "c", [7, 5])["grid"] == [7, 5]
    assert bb.canvas_resize(root, "c", "0x0")["grid"] == [1, 1]
    assert bb.canvas_resize(root, "c", "999x999")["grid"] == [
        bb.MAX_GRID, bb.MAX_GRID]
    board = bb.read_board(root)
    assert board["canvases"]["c"]["grid"] == [bb.MAX_GRID, bb.MAX_GRID]
    assert board["canvases"]["c"]["cells"]["a"]["content"] == "A"
    bb.rebuild(root)
    rebuilt = bb.read_board(root)
    assert rebuilt["canvases"] == board["canvases"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_same_grid_and_missing_canvas_are_noops_and_free_create_stays(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c", grid="4x4")
    assert bb.canvas_resize(root, "c", "4x4") == {
        "ok": True, "canvas": "c", "grid": [4, 4]}
    assert bb.canvas_resize(root, "ghost", "8x4") == {
        "ok": True, "canvas": "ghost", "grid": [8, 4]}
    assert _resize_events(root) == []
    free = bb.canvas_create(root, "free")
    assert free["ok"] is True and free["grid"] is None
    assert bb.read_board(root)["canvases"]["free"]["grid"] is None
