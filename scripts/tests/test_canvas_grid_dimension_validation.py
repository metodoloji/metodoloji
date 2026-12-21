"""E-427: canvas grid parsing refuses boolean and float dimensions.

The bench `scripts/bench/bench_canvas_grid_dimension_validation.py` is the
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


def _events(root):
    return bb.event_entries(bb.board_paths(root))


def test_bool_and_float_dimensions_are_refused_by_create_and_resize(tmp_path):
    root = str(tmp_path)
    create_error = {"ok": False, "error": "canvas-create needs a valid --grid WxH"}
    bad_create = ([True, False], [True, 4], (4, False),
                  [4.5, 2], [4, 2.9], (3.0, 4), "truex4", "4.5x2")
    for i, grid in enumerate(bad_create):
        assert bb.canvas_create(root, f"c{i}", grid=grid) == create_error
    assert bb.read_board(root)["canvases"] == {}
    assert _events(root) == []

    bb.canvas_create(root, "c", grid="4x4")
    bb.canvas_set(root, "c", "A1", "kept", kind="decision")
    mark = len(_events(root))
    resize_error = {"ok": False, "error": "canvas-resize needs a valid --grid WxH"}
    bad_resize = ([True, False], [True, 8], [7.9, 5], (6, 3.2), "6.5x3")
    for grid in bad_resize:
        assert bb.canvas_resize(root, "c", grid) == resize_error
    board = bb.read_board(root)
    assert board["canvases"]["c"]["grid"] == [4, 4]
    assert board["canvases"]["c"]["cells"]["A1"]["content"] == "kept"
    assert len(_events(root)) == mark


def test_invalid_dimensions_do_not_reassert_a_retired_canvas(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c", grid="4x4")
    bb.retire(root, "c", reason="old")
    before = bb.retired_map(root)["c"]
    mark = len(_events(root))
    assert bb.canvas_create(root, "c", grid=[True, 4]) == {
        "ok": False, "error": "canvas-create needs a valid --grid WxH"}
    assert bb.canvas_resize(root, "c", [4.5, 4]) == {
        "ok": False, "error": "canvas-resize needs a valid --grid WxH"}
    assert bb.retired_map(root)["c"] == before
    assert bb.read_board(root)["canvases"]["c"]["grid"] == [4, 4]
    assert len(_events(root)) == mark


def test_valid_integer_string_and_sequence_grids_still_parse_and_replay(tmp_path):
    root = str(tmp_path)
    assert bb.canvas_create(root, "s", grid=("2", " 5 "))["grid"] == [2, 5]
    assert bb.canvas_create(root, "u", grid=" 8X2 ")["grid"] == [8, 2]
    assert bb.canvas_create(root, "t", grid=[1, 999])["grid"] == [1, bb.MAX_GRID]
    assert bb.canvas_create(root, "z", grid=(" 0 ", "-3"))["grid"] == [1, 1]
    assert bb.canvas_resize(root, "u", [" 7 ", "3"])["grid"] == [7, 3]
    bb.canvas_set(root, "s", "A1", "hello")
    before = bb.read_board(root)
    bb.rebuild(root)
    after = bb.read_board(root)
    assert after["canvases"] == before["canvases"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
    free = bb.canvas_create(root, "free")
    assert free["ok"] is True and free["grid"] is None
