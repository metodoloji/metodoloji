"""E-415: canvas remove, clear and resize refuse blank selectors.

The bench `scripts/bench/bench_canvas_blank_selector_validation.py` is the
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


def test_blank_selectors_are_refused_before_mutating(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c", grid="4x4")
    bb.canvas_set(root, "c", "A1", "x", kind="decision")
    before = len(_events(root))
    remove_error = {"ok": False,
                    "error": "canvas-remove needs --name and --cell"}
    clear_error = {"ok": False, "error": "canvas-clear needs --name"}
    resize_error = {"ok": False, "error": "canvas-resize needs --name"}
    for bad in ("", None, "   "):
        assert bb.canvas_remove(root, bad, "A1") == remove_error
        assert bb.canvas_remove(root, "c", bad) == remove_error
        assert bb.canvas_clear(root, bad) == clear_error
        assert bb.canvas_resize(root, bad, "2x2") == resize_error
    board = bb.read_board(root)
    assert list(board["canvases"]["c"]["cells"]) == ["A1"]
    assert board["canvases"]["c"]["grid"] == [4, 4]
    assert len(_events(root)) == before


def test_padded_and_valid_selectors_keep_noop_and_reassert_behavior(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c", grid="4x4")
    bb.canvas_set(root, "c", "A1", "x")
    bb.canvas_set(root, "c", "B2", "y")
    assert bb.canvas_remove(root, " c ", " A1 ") == {
        "ok": True, "canvas": "c", "cell": "A1"}
    assert bb.canvas_clear(root, "  c  ") == {
        "ok": True, "canvas": "c", "cleared": 1}
    assert bb.canvas_resize(root, " c ", " 6x3 ") == {
        "ok": True, "canvas": "c", "grid": [6, 3]}
    before = len(_events(root))
    assert bb.canvas_remove(root, "c", "A1") == {
        "ok": True, "canvas": "c", "cell": "A1"}
    assert bb.canvas_clear(root, "c") == {
        "ok": True, "canvas": "c", "cleared": 0}
    assert bb.canvas_resize(root, "c", "6x3") == {
        "ok": True, "canvas": "c", "grid": [6, 3]}
    assert bb.canvas_resize(root, "ghost", "8x8") == {
        "ok": True, "canvas": "ghost", "grid": [8, 8]}
    assert len(_events(root)) == before


def test_retired_reassertion_and_replay_stay_consistent(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c", grid="4x4")
    bb.canvas_set(root, "c", "A1", "x")
    bb.canvas_set(root, "c", "B2", "y")
    bb.retire(root, "c", reason="old")
    before = len(_events(root))
    for call in (lambda: bb.canvas_remove(root, "", "A1"),
                 lambda: bb.canvas_clear(root, ""),
                 lambda: bb.canvas_resize(root, "", "2x2")):
        assert call()["ok"] is False
    board = bb.read_board(root)
    assert set(board["canvases"]["c"]["cells"]) == {"A1", "B2"}
    assert board["canvases"]["c"]["grid"] == [4, 4]
    assert "c" in board["retired"]
    assert len(_events(root)) == before
    assert bb.canvas_remove(root, "c", "A1")["ok"] is True
    assert bb.canvas_clear(root, "c")["cleared"] == 1
    assert bb.canvas_resize(root, "c", "6x6")["grid"] == [6, 6]
    snapshot = bb.read_board(root)
    assert snapshot["retired"] == {}
    assert snapshot["canvases"]["c"]["cells"] == {}
    bb.rebuild(root)
    rebuilt = bb.read_board(root)
    assert rebuilt["canvases"] == snapshot["canvases"]
    assert rebuilt["retired"] == snapshot["retired"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
