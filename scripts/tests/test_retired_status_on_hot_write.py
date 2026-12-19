"""E-333: a hot write does not resurrect a retired status key.

The bench `scripts/bench/bench_retired_status_on_hot_write.py` is the measured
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


def test_hot_write_keeps_retired_status_retired(tmp_path):
    bb.write_key(str(tmp_path), "status", "done", type_="state")
    bb.retire(str(tmp_path), "status", reason="finished")
    bb.write_key(str(tmp_path), "story.1-1", "in progress", type_="state",
                 hot=True)
    board = bb.read_board(str(tmp_path))
    assert "status" in board["retired"]
    assert board["keys"]["status"]["value"] == "done"
    assert "status" not in (bb.compact_context(str(tmp_path)).get("focus") or {})


def test_hot_write_still_corrects_active_done_status(tmp_path):
    bb.write_key(str(tmp_path), "status", "done", type_="state")
    bb.write_key(str(tmp_path), "story.1-1", "in progress", type_="state",
                 hot=True)
    board = bb.read_board(str(tmp_path))
    assert board["keys"]["status"]["value"] == "in-progress"
    assert (bb.compact_context(str(tmp_path)).get("focus") or {}).get(
        "status") == "in-progress"
