"""E-374: no-op list edits do not refresh key updated.

The bench `scripts/bench/bench_list_noop_edit.py` is the measured contract;
these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys
import time

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def test_noop_list_edits_keep_updated_and_replay(tmp_path):
    bb.list_add(str(tmp_path), "l", "i1")
    bb.list_remove(str(tmp_path), "l", item="i1")
    time.sleep(0.01)
    before = bb.read_board(str(tmp_path))["keys"]["l"]["updated"]
    time.sleep(0.01)
    bb.list_remove(str(tmp_path), "l", item="nope")
    bb.list_remove(str(tmp_path), "l", index=99)
    bb.list_clear(str(tmp_path), "l")
    assert bb.read_board(str(tmp_path))["keys"]["l"]["updated"] == before
    bb.rebuild(str(tmp_path))
    assert bb.read_board(str(tmp_path))["keys"]["l"]["updated"] == before


def test_real_list_edits_refresh_and_reassert_retired(tmp_path):
    bb.list_add(str(tmp_path), "l", "i1")
    time.sleep(0.01)
    t0 = bb.read_board(str(tmp_path))["keys"]["l"]["updated"]
    bb.list_add(str(tmp_path), "l", "i2")
    t1 = bb.read_board(str(tmp_path))["keys"]["l"]["updated"]
    assert t1 > t0
    bb.list_remove(str(tmp_path), "l", index=0)
    t2 = bb.read_board(str(tmp_path))["keys"]["l"]["updated"]
    assert t2 > t1
    assert bb.read_board(str(tmp_path))["keys"]["l"]["value"] == ["i2"]
    bb.retire(str(tmp_path), "l", reason="done")
    bb.list_remove(str(tmp_path), "l", item="nope")
    assert "l" in bb.retired_map(str(tmp_path))
    bb.list_clear(str(tmp_path), "l")
    assert "l" not in bb.retired_map(str(tmp_path))
    assert bb.read_board(str(tmp_path))["keys"]["l"]["value"] == []
