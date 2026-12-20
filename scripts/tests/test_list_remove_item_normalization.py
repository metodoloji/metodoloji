"""E-399: the list_remove item selector normalizes like list_add stores items.

The bench `scripts/bench/bench_list_remove_item_normalization.py` is the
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


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def test_padded_item_selector_removes_trimmed_stored_item(tmp_path):
    root = str(tmp_path)
    bb.list_add(root, "l", "  foo  ")
    assert bb.read_board(root)["keys"]["l"]["value"] == ["foo"]
    assert bb.list_remove(root, "l", item="  foo  ") == {
        "ok": True, "key": "l", "removed": 1, "count": 0}
    assert bb.read_board(root)["keys"]["l"]["value"] == []


def test_blank_item_selector_is_noop_without_event(tmp_path):
    root = str(tmp_path)
    bb.list_add(root, "l", "foo")
    n = _events(root)
    assert bb.list_remove(root, "l", item="   ")["removed"] == 0
    assert _events(root) == n
    assert bb.read_board(root)["keys"]["l"]["value"] == ["foo"]


def test_padded_selector_removes_one_duplicate_and_replays(tmp_path):
    root = str(tmp_path)
    bb.list_add(root, "l", "foo")
    bb.list_add(root, "l", "foo")
    ack = bb.list_remove(root, "l", item="  foo  ")
    assert ack["removed"] == 1 and ack["count"] == 1
    assert bb.read_board(root)["keys"]["l"]["value"] == ["foo"]
    bb.rebuild(root)
    assert bb.read_board(root)["keys"]["l"]["value"] == ["foo"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_removal_by_index_and_retired_reassert_preserved(tmp_path):
    root = str(tmp_path)
    for it in ("a", "b", "c"):
        bb.list_add(root, "l", it)
    assert bb.list_remove(root, "l", index=0)["count"] == 2
    assert bb.list_remove(root, "l", index=99)["removed"] == 0
    bb.retire(root, "l", reason="superseded")
    assert "l" in bb.retired_map(root)
    assert bb.list_remove(root, "l", item=" b ")["removed"] == 1
    assert "l" not in bb.retired_map(root)
    assert bb.read_board(root)["keys"]["l"]["value"] == ["c"]
