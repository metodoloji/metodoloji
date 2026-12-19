"""E-350: a list mutation that changes a key re-asserts it like a write.

The bench `scripts/bench/bench_retired_list_reassert.py` is the measured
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


def test_list_add_on_retired_key_reasserts_it(tmp_path):
    bb.list_add(str(tmp_path), "notes", "old")
    bb.retire(str(tmp_path), "notes", reason="withdrawn")
    bb.list_add(str(tmp_path), "notes", "new")
    board = bb.read_board(str(tmp_path))
    assert board["keys"]["notes"]["value"] == ["old", "new"]
    assert "notes" not in board["retired"]


def test_rebuild_keeps_list_add_reassertion(tmp_path):
    bb.list_add(str(tmp_path), "notes", "old")
    bb.retire(str(tmp_path), "notes", reason="withdrawn")
    bb.list_add(str(tmp_path), "notes", "new")
    bb.rebuild(str(tmp_path))
    board = bb.read_board(str(tmp_path))
    assert board["keys"]["notes"]["value"] == ["old", "new"]
    assert "notes" not in board["retired"]


def test_list_remove_and_clear_reassert_only_on_change(tmp_path):
    bb.list_add(str(tmp_path), "notes", "a")
    bb.list_add(str(tmp_path), "notes", "b")
    bb.retire(str(tmp_path), "notes", reason="withdrawn")
    bb.list_remove(str(tmp_path), "notes", item="absent")
    assert "notes" in bb.retired_map(str(tmp_path))
    bb.list_remove(str(tmp_path), "notes", item="a")
    assert "notes" not in bb.retired_map(str(tmp_path))
    assert bb.read_board(str(tmp_path))["keys"]["notes"]["value"] == ["b"]
    bb.retire(str(tmp_path), "notes", reason="withdrawn")
    bb.list_clear(str(tmp_path), "notes")
    board = bb.read_board(str(tmp_path))
    assert board["keys"]["notes"]["value"] == []
    assert "notes" not in board["retired"]
