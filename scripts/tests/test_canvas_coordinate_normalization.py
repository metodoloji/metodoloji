"""E-420: canvas set and move normalize and refuse invalid cell coordinates.

The bench `scripts/bench/bench_canvas_coordinate_normalization.py` is the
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


def _with_cells(root):
    bb.canvas_create(root, "c", grid="4x4")
    bb.canvas_set(root, "c", "A", "alpha", kind="decision", x=1, y=2)
    bb.canvas_set(root, "c", "B", "beta", kind="note", x=5, y=6)


def test_invalid_coordinates_are_refused_without_events(tmp_path):
    root = str(tmp_path)
    _with_cells(root)
    before = len(_events(root))
    set_error = {"ok": False,
                 "error": "canvas-set needs integer --x/--y coords"}
    move_error = {"ok": False,
                  "error": "canvas-move needs integer --x/--y coords"}
    for bad in ("abc", [1], 3.5, True):
        assert bb.canvas_set(root, "c", "A", "changed", x=bad) == set_error
        assert bb.canvas_set(root, "c", "A", "changed", y=bad) == set_error
        assert bb.canvas_move(root, "c", "A", "C3", x=bad) == move_error
        assert bb.canvas_move(root, "c", "A", "C3", y=bad) == move_error
    cells = bb.read_board(root)["canvases"]["c"]["cells"]
    assert cells["A"] == {**cells["A"], "content": "alpha",
                          "kind": "decision", "x": 1, "y": 2}
    assert cells["B"] == {**cells["B"], "content": "beta",
                          "kind": "note", "x": 5, "y": 6}
    assert len(_events(root)) == before


def test_coordinates_normalize_trimmed_ints_and_blank_as_omitted(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c", grid="4x4")
    assert bb.canvas_set(root, "c", "C3", "gamma", x=" 7 ", y=" 8 ") == {
        "ok": True, "canvas": "c", "cell": "C3", "cells": 1}
    assert bb.canvas_set(root, "c", "D4", "delta", x="   ", y=None) == {
        "ok": True, "canvas": "c", "cell": "D4", "cells": 2}
    cells = bb.read_board(root)["canvases"]["c"]["cells"]
    assert cells["C3"]["x"] == 7 and cells["C3"]["y"] == 8
    assert cells["D4"]["x"] is None and cells["D4"]["y"] is None
    events = [e for e in _events(root) if e["event"] == "canvas_cell"]
    assert len(events) == 2
    assert events[0]["x"] == 7 and events[0]["y"] == 8
    assert events[1]["x"] is None and events[1]["y"] is None
    assert bb.canvas_move(root, "c", "C3", "C3", x=" 10 ", y=" 20 ") == {
        "ok": True, "canvas": "c", "from": "C3", "to": "C3", "moved": True}
    moved = bb.read_board(root)["canvases"]["c"]["cells"]["C3"]
    assert moved["x"] == 10 and moved["y"] == 20


def test_retired_canvas_refusal_and_reassertion_replay(tmp_path):
    root = str(tmp_path)
    _with_cells(root)
    bb.retire(root, "c", reason="old")
    before = len(_events(root))
    assert bb.canvas_set(root, "c", "A", "x", x="abc")["ok"] is False
    assert bb.canvas_move(root, "c", "A", "C3", y=[1])["ok"] is False
    board = bb.read_board(root)
    assert "c" in board["retired"]
    assert set(board["canvases"]["c"]["cells"]) == {"A", "B"}
    assert len(_events(root)) == before
    assert bb.canvas_set(root, "c", "A", "alpha2", x=" 3 ", y=4)["ok"] is True
    assert bb.canvas_move(root, "c", "A", "T9", x=" 5 ", y=" 6")["ok"] is True
    board = bb.read_board(root)
    assert board["retired"] == {}
    assert set(board["canvases"]["c"]["cells"]) == {"T9", "B"}
    assert board["canvases"]["c"]["cells"]["T9"]["x"] == 5
    assert board["canvases"]["c"]["cells"]["T9"]["y"] == 6
    bb.rebuild(root)
    rebuilt = bb.read_board(root)
    assert rebuilt["canvases"] == board["canvases"]
    assert rebuilt["retired"] == board["retired"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
