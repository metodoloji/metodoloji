"""E-423: list_remove validates and normalizes its index selector.

The bench `scripts/bench/bench_list_remove_index_validation.py` is the
measured contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def _events(root, kind=None):
    rows = bb.event_entries(bb.board_paths(root))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def test_invalid_indices_are_refused_without_crashing_or_events(tmp_path):
    root = str(tmp_path)
    for it in ("a", "b", "c"):
        bb.list_add(root, "l", it)
    before = len(_events(root))
    error = {"ok": False, "error": "list-remove needs an integer --index"}
    for bad in ("abc", [1], {"n": 1}, 1.5, True, False):
        assert bb.list_remove(root, "l", index=bad) == error
    selector = {"ok": False, "error": "list-remove needs --item or --index"}
    assert bb.list_remove(root, "l") == selector
    assert bb.list_remove(root, "l", index="   ") == selector
    assert bb.read_board(root)["keys"]["l"]["value"] == ["a", "b", "c"]
    assert len(_events(root)) == before


def test_padded_and_negative_indices_remove_ints_and_replay(tmp_path):
    root = str(tmp_path)
    for it in ("a", "b", "c"):
        bb.list_add(root, "l", it)
    assert bb.list_remove(root, "l", index=" 1 ") == {
        "ok": True, "key": "l", "removed": 1, "count": 2}
    event = _events(root, "list_remove")[-1]
    assert event["index"] == 1 and isinstance(event["index"], int)
    assert bb.list_remove(root, "l", index=-1) == {
        "ok": True, "key": "l", "removed": 1, "count": 1}
    assert bb.list_remove(root, "l", index=" -0 ")["removed"] == 1
    assert bb.read_board(root)["keys"]["l"]["value"] == []
    assert bb.list_remove(root, "l", index=99)["removed"] == 0
    board = bb.read_board(root)
    bb.rebuild(root)
    assert bb.read_board(root)["keys"] == board["keys"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
