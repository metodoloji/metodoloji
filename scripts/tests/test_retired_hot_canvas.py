"""E-361: a retired canvas cannot stay or become the live hot canvas.

The bench `scripts/bench/bench_retired_hot_canvas.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import json
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def test_retiring_focused_canvas_clears_hot_canvas(tmp_path):
    bb.canvas_create(str(tmp_path), "m", grid="8x8")
    bb.canvas_focus(str(tmp_path), "m")
    bb.retire(str(tmp_path), "m", reason="done")
    assert bb.read_board(str(tmp_path))["hot_canvas"] is None
    assert bb.compact_context(str(tmp_path))["hot_canvas"] is None
    assert bb.doctor(str(tmp_path))["checks"]["focus"]["hot_canvas"] is None


def test_focusing_retired_canvas_does_not_store_focus(tmp_path):
    bb.canvas_create(str(tmp_path), "m")
    bb.retire(str(tmp_path), "m", reason="done")
    ack = bb.canvas_focus(str(tmp_path), "m")
    assert ack["hot_canvas"] is None
    assert bb.read_board(str(tmp_path))["hot_canvas"] is None


def test_rebuild_after_retire_then_focus_keeps_hot_canvas_empty(tmp_path):
    bb.canvas_create(str(tmp_path), "m")
    bb.retire(str(tmp_path), "m", reason="done")
    bb.canvas_focus(str(tmp_path), "m")
    bb.rebuild(str(tmp_path))
    snap = json.loads((tmp_path / ".metodoloji" / "blackboard.json")
                      .read_text(encoding="utf-8"))
    assert snap.get("hot_canvas") is None


def test_active_canvas_focus_preserved(tmp_path):
    bb.canvas_create(str(tmp_path), "a")
    assert bb.canvas_focus(str(tmp_path), "a")["hot_canvas"] == "a"
    assert bb.read_canvas(str(tmp_path), "a")["focused"] is True
