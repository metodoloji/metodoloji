"""E-352: setting hot focus on a retired key never stores it as focus.

The bench `scripts/bench/bench_retired_hot_set.py` is the measured contract;
these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def test_set_hot_on_retired_key_leaves_no_focus(tmp_path):
    bb.write_key(str(tmp_path), "story.1-1", "done", type_="state")
    bb.retire(str(tmp_path), "story.1-1", reason="finished")
    ack = bb.set_hot(str(tmp_path), "story.1-1")
    assert ack == {"ok": True, "hot": None}
    assert bb.read_board(str(tmp_path)).get("hot") is None
    bb.rebuild(str(tmp_path))
    assert bb.read_board(str(tmp_path)).get("hot") is None


def test_set_hot_on_retired_key_clears_active_focus(tmp_path):
    bb.write_key(str(tmp_path), "story.1-2", "queued", type_="state")
    bb.set_hot(str(tmp_path), "story.1-2")
    bb.write_key(str(tmp_path), "story.1-1", "done", type_="state")
    bb.retire(str(tmp_path), "story.1-1", reason="finished")
    bb.set_hot(str(tmp_path), "story.1-1")
    assert bb.read_board(str(tmp_path)).get("hot") is None


def test_active_hot_and_rewrite_still_set_focus(tmp_path):
    bb.write_key(str(tmp_path), "story.1-2", "queued", type_="state")
    bb.set_hot(str(tmp_path), "story.1-2")
    assert bb.read_board(str(tmp_path))["hot"] == "story.1-2"
    bb.write_key(str(tmp_path), "story.1-3", "done", type_="state")
    bb.retire(str(tmp_path), "story.1-3", reason="finished")
    bb.write_key(str(tmp_path), "story.1-3", "restarted", type_="state",
                 hot=True)
    assert bb.read_board(str(tmp_path))["hot"] == "story.1-3"
