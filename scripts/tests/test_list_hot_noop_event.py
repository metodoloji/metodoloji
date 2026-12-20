"""E-383: no-op list edits and focus changes append no event to the log.

The bench `scripts/bench/bench_list_hot_noop_event.py` is the measured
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


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def test_noop_list_remove_and_clear_append_no_event(tmp_path):
    root = str(tmp_path)
    bb.list_add(root, "l", "i1")
    bb.write_key(root, "empty", "", type_="list")
    n = _events(root)
    assert bb.list_remove(root, "l", item="nope")["removed"] == 0
    assert bb.list_remove(root, "l", index=99)["removed"] == 0
    assert bb.list_remove(root, "ghost", index=0)["removed"] == 0
    assert bb.list_clear(root, "empty")["cleared"] == 0
    assert bb.list_clear(root, "ghost")["cleared"] == 0
    assert _events(root) == n
    assert bb.list_clear(root, "l")["cleared"] == 1
    assert _events(root) == n + 1
    assert bb.list_clear(root, "l")["cleared"] == 0
    assert _events(root) == n + 1


def test_noop_list_remove_keeps_retired_marker(tmp_path):
    root = str(tmp_path)
    bb.list_add(root, "l", "i1")
    bb.retire(root, "l", reason="done")
    n = _events(root)
    assert bb.list_remove(root, "l", item="nope")["removed"] == 0
    assert _events(root) == n
    assert "l" in bb.retired_map(root)


def test_noop_set_hot_appends_no_event(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "a", "v")
    bb.write_key(root, "b", "v")
    n = _events(root)
    assert bb.set_hot(root, None)["hot"] is None
    assert bb.set_hot(root, "ghost")["hot"] is None
    assert _events(root) == n
    assert bb.set_hot(root, "a")["hot"] == "a"
    n = _events(root)
    assert bb.set_hot(root, "a")["hot"] == "a"
    assert _events(root) == n
    assert bb.set_hot(root, "b")["hot"] == "b"
    n = _events(root)
    assert bb.set_hot(root, None)["hot"] is None
    assert _events(root) == n + 1
    n = _events(root)
    assert bb.set_hot(root, None)["hot"] is None
    assert _events(root) == n


def test_noop_set_hot_retired_key_appends_no_event(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "old", "v")
    bb.retire(root, "old", reason="done")
    n = _events(root)
    assert bb.set_hot(root, "old")["hot"] is None
    assert _events(root) == n
