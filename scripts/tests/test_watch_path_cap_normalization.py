"""E-407: the tool target cap matches the watch path budget it is matched against.

The bench `scripts/bench/bench_watch_path_cap_normalization.py` is the measured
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


def test_overlong_watched_path_matches_same_touch(tmp_path):
    root = str(tmp_path)
    long_path = "a" * 350
    cap = "a" * 300
    bb.canvas_create(root, "c")
    watch = bb.canvas_watch(root, "c", long_path)
    assert watch["watch"] == [cap]
    out = bb.stamp_tool_event(root, "Edit", long_path)
    assert out == {"ok": True, "touched": 1, "canvases": ["c"]}
    board = bb.read_board(root)
    assert list(board["canvases"]["c"]["cells"]) == ["a" * 60]
    assert board["keys"]["last_tool.Edit"]["value"] == cap
    events = [e for e in bb.event_entries(bb.board_paths(root))
              if e.get("event") == "tool"]
    assert events[0]["target"] == cap


def test_padded_overlong_watch_and_touch_normalize(tmp_path):
    root = str(tmp_path)
    long_path = "a" * 350
    cap = "a" * 300
    bb.canvas_create(root, "c")
    bb.canvas_watch(root, "c", "  " + long_path + "  ")
    out = bb.stamp_tool_event(root, "Edit", "  " + long_path + "  ")
    assert out["touched"] == 1
    board = bb.read_board(root)
    assert board["canvases"]["c"]["watch"] == [cap]
    assert board["keys"]["last_tool.Edit"]["value"] == cap


def test_unwatch_overlong_path_removes_watch(tmp_path):
    root = str(tmp_path)
    long_path = "a" * 350
    bb.canvas_create(root, "c")
    bb.canvas_watch(root, "c", long_path)
    removed = bb.canvas_watch(root, "c", "  " + long_path + "  ", remove=True)
    assert removed["watch"] == []
    touch = bb.stamp_tool_event(root, "Edit", long_path)
    assert touch["touched"] == 0
    assert bb.read_board(root)["canvases"]["c"]["cells"] == {}


def test_distinct_and_retired_canvas_preserved(tmp_path):
    root = str(tmp_path)
    long_path = "a" * 350
    bb.canvas_create(root, "c")
    bb.canvas_watch(root, "c", long_path)
    other = bb.stamp_tool_event(root, "Edit", "b" * 350)
    assert other["touched"] == 0
    bb.retire(root, "c", reason="done")
    retired = bb.stamp_tool_event(root, "Edit", long_path)
    assert retired["touched"] == 0
    assert bb.read_board(root)["canvases"]["c"]["cells"] == {}

    bb.canvas_create(root, "d")
    bb.canvas_watch(root, "d", "src/")
    bb.stamp_tool_event(root, "Edit", " src/nested/a.py ")
    board = bb.read_board(root)
    assert "src/nested/a.py" in board["canvases"]["d"]["cells"]
    bb.rebuild(root)
    after = bb.read_board(root)
    assert after["canvases"]["d"]["watch"] == ["src/"]
    assert "src/nested/a.py" in after["canvases"]["d"]["cells"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
