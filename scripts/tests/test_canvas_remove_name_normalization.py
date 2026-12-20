"""E-400: canvas_remove looks up and announces the normalized canvas name.

The bench `scripts/bench/bench_canvas_remove_name_normalization.py` is the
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


def _entries(root):
    return bb.event_entries(bb.board_paths(str(root)))


def test_padded_canvas_name_removes_cell(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_set(root, "c", "A1", "x")
    mark = len(_entries(root))
    ack = bb.canvas_remove(root, " c ", " A1 ")
    new = _entries(root)[mark:]
    assert ack == {"ok": True, "canvas": "c", "cell": "A1"}
    assert bb.read_board(root)["canvases"]["c"]["cells"] == {}
    assert len(new) == 1 and new[0]["event"] == "canvas_remove"
    assert new[0]["name"] == "c" and new[0]["cell"] == "A1"


def test_padded_canvas_name_routes_trimmed_alert(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_set(root, "c", "A1", "x")
    bb.subscribe(root, "w", "canvas:c", channel="notes")
    bb.canvas_remove(root, " c ", " A1 ")
    alerts = bb.pending_alerts(root, "notes")
    assert len(alerts) == 1
    assert "canvas 'c' cell 'A1' removed" in alerts[0]["text"]


def test_padded_name_absent_cell_or_missing_canvas_is_noop(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_set(root, "c", "A1", "x")
    n = len(_entries(root))
    assert bb.canvas_remove(root, " c ", "ZZ") == {
        "ok": True, "canvas": "c", "cell": "ZZ"}
    assert bb.canvas_remove(root, " missing ", "A1") == {
        "ok": True, "canvas": "missing", "cell": "A1"}
    assert len(_entries(root)) == n
    assert "A1" in bb.read_board(root)["canvases"]["c"]["cells"]
