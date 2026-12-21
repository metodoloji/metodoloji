"""E-416: canvas move refuses to overwrite an occupied destination cell.

The bench `scripts/bench/bench_canvas_move_destination_guard.py` is the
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


def _move_events(root):
    return [e for e in bb.event_entries(bb.board_paths(root))
            if e.get("event") == "canvas_move"]


def _with_cells(root):
    bb.canvas_create(root, "c", grid="4x4")
    bb.canvas_set(root, "c", "A", "alpha", kind="decision", x=1, y=2)
    bb.canvas_set(root, "c", "B", "beta", kind="note", x=5, y=6)


def test_occupied_destination_is_refused_on_active_and_retired_canvas(tmp_path):
    root = str(tmp_path)
    _with_cells(root)
    error = {"ok": False, "error": "canvas-move destination 'B' is occupied"}
    before = len(_move_events(root))
    assert bb.canvas_move(root, "c", "A", "B") == error
    assert bb.canvas_move(root, "c", "A", " B ") == error
    cells = bb.read_board(root)["canvases"]["c"]["cells"]
    assert set(cells) == {"A", "B"}
    assert cells["A"]["content"] == "alpha" and cells["A"]["kind"] == "decision"
    assert cells["A"]["x"] == 1 and cells["A"]["y"] == 2
    assert cells["B"]["content"] == "beta" and cells["B"]["x"] == 5
    assert len(_move_events(root)) == before
    bb.retire(root, "c", reason="old")
    before = len(_move_events(root))
    assert bb.canvas_move(root, "c", "A", "B") == error
    board = bb.read_board(root)
    assert set(board["canvases"]["c"]["cells"]) == {"A", "B"}
    assert "c" in board["retired"]
    assert len(_move_events(root)) == before


def test_empty_destinations_self_reposition_and_replay_still_work(tmp_path):
    root = str(tmp_path)
    _with_cells(root)
    assert bb.canvas_move(root, " c ", " A ", " Z9 ", x=9, y=8) == {
        "ok": True, "canvas": "c", "from": "A", "to": "Z9", "moved": True}
    cells = bb.read_board(root)["canvases"]["c"]["cells"]
    assert cells["Z9"]["content"] == "alpha" and cells["Z9"]["x"] == 9
    assert cells["B"]["content"] == "beta"
    assert bb.canvas_move(root, "c", "zz", "B") == {
        "ok": True, "canvas": "c", "from": "zz", "to": "B", "moved": False}
    assert bb.canvas_move(root, "c", "Z9", "Z9", x=10, y=20)["moved"] is True
    assert bb.read_board(root)["canvases"]["c"]["cells"]["Z9"]["x"] == 10
    before = bb.read_board(root)
    bb.rebuild(root)
    after = bb.read_board(root)
    assert after["canvases"] == before["canvases"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_retired_canvas_reasserts_on_real_move_to_empty_id(tmp_path):
    root = str(tmp_path)
    _with_cells(root)
    bb.retire(root, "c", reason="old")
    before = len(_move_events(root))
    assert bb.canvas_move(root, "c", "A", "T9") == {
        "ok": True, "canvas": "c", "from": "A", "to": "T9", "moved": True}
    board = bb.read_board(root)
    assert set(board["canvases"]["c"]["cells"]) == {"T9", "B"}
    assert board["retired"] == {}
    assert len(_move_events(root)) == before + 1
    bb.rebuild(root)
    rebuilt = bb.read_board(root)
    assert rebuilt["canvases"] == board["canvases"]
    assert rebuilt["retired"] == board["retired"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
