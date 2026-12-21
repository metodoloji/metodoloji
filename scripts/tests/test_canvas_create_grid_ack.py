"""E-414: canvas create reports the grid actually stored on the canvas.

The bench `scripts/bench/bench_canvas_create_grid_ack.py` is the measured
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


def _create_events(root):
    return [e for e in bb.event_entries(bb.board_paths(root))
            if e.get("event") == "canvas_create"]


def test_existing_canvas_keeps_stored_grid_in_ack_and_events(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c", grid="4x4")
    before = len(_create_events(root))
    for grid in ("8x8", "4x4", None, " 8x8 "):
        assert bb.canvas_create(root, "c", grid=grid) == {
            "ok": True, "canvas": "c", "grid": [4, 4],
            "existed": True, "focused": False}
    assert bb.read_board(root)["canvases"]["c"]["grid"] == [4, 4]
    assert len(_create_events(root)) == before
    focused = bb.canvas_create(root, "c", grid="8x8", focus=True)
    assert focused == {"ok": True, "canvas": "c", "grid": [4, 4],
                       "existed": True, "focused": True}
    assert bb.read_board(root)["hot_canvas"] == "c"
    appended = _create_events(root)[before:]
    assert len(appended) == 1 and appended[0]["grid"] == [4, 4]
    assert bb.read_board(root)["canvases"]["c"]["grid"] == [4, 4]


def test_retired_existing_canvas_reasserts_with_stored_grid(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c", grid="4x4")
    bb.retire(root, "c", reason="old")
    before = len(_create_events(root))
    ack = bb.canvas_create(root, "c", grid="8x8")
    assert ack == {"ok": True, "canvas": "c", "grid": [4, 4],
                   "existed": True, "focused": False}
    board = bb.read_board(root)
    assert board["canvases"]["c"]["grid"] == [4, 4]
    assert board["retired"] == {}
    appended = _create_events(root)[before:]
    assert len(appended) == 1 and appended[0]["grid"] == [4, 4]


def test_new_canvases_keep_requested_grid_and_replay_is_clean(tmp_path):
    root = str(tmp_path)
    sized = bb.canvas_create(root, "s", grid="6x2")
    free = bb.canvas_create(root, "f")
    assert sized["grid"] == [6, 2] and free["grid"] is None
    bb.canvas_create(root, "s", grid="9x9")
    before = bb.read_board(root)
    assert before["canvases"]["s"]["grid"] == [6, 2]
    bb.rebuild(root)
    after = bb.read_board(root)
    assert after["canvases"] == before["canvases"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
