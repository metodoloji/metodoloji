"""E-334: reading a legacy snapshot ignores a hot key that is retired.

The bench `scripts/bench/bench_retired_hot_snapshot_read.py` is the measured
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
from modules import blackboard_diagnostics as diag  # noqa: E402


def _legacy_hot_snapshot(root: pathlib.Path, *, hot: str, retired=()) -> None:
    board = bb._empty_board()
    board["keys"][hot] = {"value": "run", "type": "state", "updated": 1.0}
    for key in retired:
        board["retired"][key] = {"reason": "finished", "ts": 1.0}
    board["hot"] = hot
    bb._write_snapshot_atomic(bb.board_paths(str(root)), board)


def test_read_board_clears_retired_hot(tmp_path):
    _legacy_hot_snapshot(tmp_path, hot="story.1-1", retired=("story.1-1",))
    assert bb.read_board(str(tmp_path))["hot"] is None
    assert bb.compact_context(str(tmp_path))["hot_meta"] is None
    focus = diag.doctor(str(tmp_path))["checks"]["focus"]
    assert focus["hot"] is None


def test_read_board_keeps_live_hot(tmp_path):
    _legacy_hot_snapshot(tmp_path, hot="story.1-2")
    assert bb.read_board(str(tmp_path))["hot"] == "story.1-2"
