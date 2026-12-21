"""E-421: list_add refuses to overwrite a text key with a list.

The bench `scripts/bench/bench_list_add_text_key_guard.py` is the measured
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


def _events(root):
    return bb.event_entries(bb.board_paths(root))


def test_list_add_refuses_text_key_without_events(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "hello", type_="decision")
    before = len(_events(root))
    error = {"ok": False, "error": "key 'k' is not a list"}
    assert bb.list_add(root, "k", "item") == error
    assert bb.list_add(root, " k ", "item") == error
    entry = bb.read_board(root)["keys"]["k"]
    assert entry["value"] == "hello" and entry["type"] == "decision"
    assert len(_events(root)) == before
    assert bb.list_clear(root, "k") == {"ok": True, "key": "k",
                                        "cleared": 0}
    assert bb.list_remove(root, "k", item="hello")["removed"] == 0
    assert bb.read_board(root)["keys"]["k"]["value"] == "hello"
    assert len(_events(root)) == before


def test_list_add_on_retired_text_key_leaves_marker_and_refuses(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "hello", type_="decision")
    bb.retire(root, "k", reason="old")
    before = len(_events(root))
    assert bb.list_add(root, "k", "item") == {
        "ok": False, "error": "key 'k' is not a list"}
    board = bb.read_board(root)
    assert board["keys"]["k"]["value"] == "hello"
    assert "k" in board["retired"]
    assert len(_events(root)) == before


def test_list_add_still_creates_appends_clears_and_reasserts_lists(tmp_path):
    root = str(tmp_path)
    assert bb.list_add(root, " fresh ", " one ") == {
        "ok": True, "key": "fresh", "count": 1}
    assert bb.list_add(root, "fresh", "two") == {
        "ok": True, "key": "fresh", "count": 2}
    assert bb.list_clear(root, "fresh") == {
        "ok": True, "key": "fresh", "cleared": 2}
    assert bb.list_add(root, "fresh", "b")["count"] == 1
    bb.list_add(root, "old", "a")
    bb.retire(root, "old", reason="old")
    assert bb.list_add(root, "old", "b") == {
        "ok": True, "key": "old", "count": 2}
    board = bb.read_board(root)
    assert board["retired"] == {}
    assert board["keys"]["old"]["value"] == ["a", "b"]
    bb.rebuild(root)
    assert bb.read_board(root)["keys"] == board["keys"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
