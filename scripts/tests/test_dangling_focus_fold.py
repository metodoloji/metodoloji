"""E-372: dangling focus targets are cleared in the fold so replay matches.

The bench `scripts/bench/bench_dangling_focus_fold.py` is the measured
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


def test_set_hot_on_missing_key_is_in_sync_and_survives_rebuild(tmp_path):
    bb.write_key(str(tmp_path), "a", "v")
    assert bb.set_hot(str(tmp_path), "ghost")["hot"] is None
    assert bb.read_board(str(tmp_path))["hot"] is None
    assert bb.doctor(str(tmp_path))["checks"]["drift"]["in_sync"] is True
    bb.rebuild(str(tmp_path))
    assert bb.read_board(str(tmp_path))["hot"] is None
    assert bb.doctor(str(tmp_path))["checks"]["drift"]["in_sync"] is True


def test_canvas_focus_on_missing_canvas_is_in_sync(tmp_path):
    bb.canvas_create(str(tmp_path), "a")
    assert bb.canvas_focus(str(tmp_path), "ghost")["hot_canvas"] is None
    assert bb.read_board(str(tmp_path))["hot_canvas"] is None
    assert bb.doctor(str(tmp_path))["checks"]["drift"]["in_sync"] is True
    bb.rebuild(str(tmp_path))
    assert bb.read_board(str(tmp_path))["hot_canvas"] is None
    assert bb.doctor(str(tmp_path))["checks"]["drift"]["in_sync"] is True


def test_active_focus_still_works_and_replays(tmp_path):
    bb.write_key(str(tmp_path), "a", "v")
    bb.canvas_create(str(tmp_path), "a")
    bb.set_hot(str(tmp_path), "a")
    bb.canvas_focus(str(tmp_path), "a")
    bb.rebuild(str(tmp_path))
    board = bb.read_board(str(tmp_path))
    assert board["hot"] == "a" and board["hot_canvas"] == "a"
    assert bb.doctor(str(tmp_path))["checks"]["drift"]["in_sync"] is True
