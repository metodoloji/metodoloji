"""E-362: canvas writes re-assert a retired canvas like key writes.

The bench `scripts/bench/bench_retired_canvas_reassert.py` is the measured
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


def test_canvas_create_reasserts_retired_canvas_and_focus(tmp_path):
    bb.canvas_create(str(tmp_path), "m", grid="8x8")
    bb.retire(str(tmp_path), "m", reason="old")
    bb.canvas_create(str(tmp_path), "m", grid="8x8")
    assert "m" not in bb.retired_map(str(tmp_path))
    assert bb.canvas_focus(str(tmp_path), "m")["hot_canvas"] == "m"
    assert bb.read_board(str(tmp_path))["hot_canvas"] == "m"


def test_canvas_set_reasserts_retired_canvas(tmp_path):
    bb.canvas_create(str(tmp_path), "m")
    bb.retire(str(tmp_path), "m", reason="old")
    bb.canvas_set(str(tmp_path), "m", "A1", "x")
    assert "m" not in bb.retired_map(str(tmp_path))
    assert "A1" in bb.read_canvas(str(tmp_path), "m")["cells"]
    bb.canvas_focus(str(tmp_path), "m")
    assert bb.read_board(str(tmp_path))["hot_canvas"] == "m"


def test_untouched_retired_canvas_stays_retired(tmp_path):
    bb.canvas_create(str(tmp_path), "m")
    bb.retire(str(tmp_path), "m", reason="old")
    assert "m" in bb.retired_map(str(tmp_path))
    assert bb.read_board(str(tmp_path))["hot_canvas"] is None
