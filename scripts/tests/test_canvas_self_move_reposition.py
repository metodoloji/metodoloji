"""E-393: moving a cell to itself with new coordinates repositions it in place.

The bench `scripts/bench/bench_canvas_self_move_reposition.py` is the measured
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


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def test_self_move_with_coordinates_repositions_in_place(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_set(root, "c", "A", "alpha", x=1, y=2)
    n = _events(root)
    ack = bb.canvas_move(root, "c", "A", "A", x=10, y=20)
    assert ack == {"ok": True, "canvas": "c", "from": "A", "to": "A", "moved": True}
    assert _events(root) == n + 1
    cell = bb.read_canvas(root, "c")["cells"]["A"]
    assert cell["content"] == "alpha" and cell["kind"] == "note"
    assert cell["x"] == 10 and cell["y"] == 20
    before = bb.read_canvas(root, "c")["cells"]
    bb.rebuild(root)
    assert bb.read_canvas(root, "c")["cells"] == before
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_self_move_without_coordinate_change_stays_noop(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_set(root, "c", "A", "alpha", x=1, y=2)
    n = _events(root)
    assert bb.canvas_move(root, "c", "A", "A")["moved"] is False
    assert bb.canvas_move(root, "c", "A", "A", x=1, y=2)["moved"] is False
    assert _events(root) == n


def test_same_cell_reposition_reasserts_retired_canvas(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_set(root, "c", "A", "alpha", x=1, y=2)
    bb.retire(root, "c", reason="done")
    ack = bb.canvas_move(root, "c", "A", "A", x=10)
    assert ack["moved"] is True
    assert "c" not in bb.retired_map(root)
    cell = bb.read_canvas(root, "c")["cells"]["A"]
    assert cell["x"] == 10 and cell["y"] == 2
