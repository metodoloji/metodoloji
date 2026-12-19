"""E-366: canvas_create with focus focuses an existing canvas like a new one.

The bench `scripts/bench/bench_existing_canvas_focus.py` is the measured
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


def test_create_with_focus_on_existing_canvas_focuses_it(tmp_path):
    bb.canvas_create(str(tmp_path), "a", grid="8x8")
    ack = bb.canvas_create(str(tmp_path), "a", grid="8x8", focus=True)
    assert ack["focused"] is True
    assert bb.read_board(str(tmp_path))["hot_canvas"] == "a"
    assert bb.read_canvas(str(tmp_path), "a")["focused"] is True


def test_create_without_focus_on_existing_canvas_keeps_current_focus(tmp_path):
    bb.canvas_create(str(tmp_path), "a")
    bb.canvas_create(str(tmp_path), "other", focus=True)
    bb.canvas_create(str(tmp_path), "a")
    assert bb.read_board(str(tmp_path))["hot_canvas"] == "other"
