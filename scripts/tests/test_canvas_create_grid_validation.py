"""E-424: canvas_create refuses an invalid grid instead of coercing it free.

The bench `scripts/bench/bench_canvas_create_grid_validation.py` is the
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


def _events(root, kind=None):
    rows = bb.event_entries(bb.board_paths(root))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def test_invalid_grids_are_refused_without_mutation(tmp_path):
    root = str(tmp_path)
    error = {"ok": False, "error": "canvas-create needs a valid --grid WxH"}
    bad_grids = ("bogus", "3x", "x4", "3x4x5", "4*4", "", "   ",
                 True, 4, 4.5, [1], [1, 2, 3], {"w": 1}, [1, "a"],
                 ("x", 2), [None, 2])
    for i, grid in enumerate(bad_grids):
        assert bb.canvas_create(root, f"c{i}", grid=grid) == error
    assert bb.read_board(root)["canvases"] == {}
    assert _events(root) == []
    bb.canvas_create(root, "keep", grid="4x4")
    before = len(_events(root))
    assert bb.canvas_create(root, "keep", grid="bogus") == error
    assert bb.read_board(root)["canvases"]["keep"]["grid"] == [4, 4]
    assert len(_events(root)) == before


def test_valid_grids_and_free_create_still_work_and_replay(tmp_path):
    root = str(tmp_path)
    assert bb.canvas_create(root, "s", grid=" 6x3 ") == {
        "ok": True, "canvas": "s", "grid": [6, 3], "existed": False,
        "focused": False}
    assert bb.canvas_create(root, "t", grid=(2, " 5 "))["grid"] == [2, 5]
    assert bb.canvas_create(root, "clamp", grid="0x999")["grid"] == [
        1, bb.MAX_GRID]
    free = bb.canvas_create(root, "free")
    assert free["ok"] is True and free["grid"] is None
    assert bb.canvas_create(root, "s", grid="8x8")["grid"] == [6, 3]
    focused = bb.canvas_create(root, "f", grid="3x2", focus=True)
    assert focused["grid"] == [3, 2] and focused["focused"] is True
    board = bb.read_board(root)
    bb.rebuild(root)
    rebuilt = bb.read_board(root)
    assert rebuilt["canvases"] == board["canvases"]
    assert rebuilt["hot_canvas"] == "f"
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
