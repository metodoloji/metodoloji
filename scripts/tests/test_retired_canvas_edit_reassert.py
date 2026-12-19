"""E-365: canvas remove, move, resize and clear re-assert a retired canvas.

The bench `scripts/bench/bench_retired_canvas_edit_reassert.py` is the measured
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


def _retired_with_cell(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.canvas_set(str(root), "m", "A1", "x")
    bb.retire(str(root), "m", reason="old")


def test_canvas_remove_move_resize_clear_reassert_retired_canvas(tmp_path):
    for op in ("remove", "move", "resize", "clear"):
        root = tmp_path / op
        root.mkdir()
        _retired_with_cell(root)
        if op == "remove":
            bb.canvas_remove(str(root), "m", "A1")
        elif op == "move":
            bb.canvas_move(str(root), "m", "A1", "B2")
        elif op == "resize":
            bb.canvas_resize(str(root), "m", "10x10")
        else:
            bb.canvas_clear(str(root), "m")
        assert "m" not in bb.retired_map(str(root)), op


def test_noop_edits_leave_retired_canvas_retired(tmp_path):
    _retired_with_cell(tmp_path)
    bb.canvas_remove(str(tmp_path), "m", "ZZ")
    assert "m" in bb.retired_map(str(tmp_path))
    bb.canvas_clear(str(tmp_path), "m")
    assert "m" not in bb.retired_map(str(tmp_path))
    bb.retire(str(tmp_path), "m", reason="old")
    bb.canvas_clear(str(tmp_path), "m")
    assert "m" in bb.retired_map(str(tmp_path))
