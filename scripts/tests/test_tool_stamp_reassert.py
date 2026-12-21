"""E-426: stamp_tool_event reasserts a retired last_tool key.

The bench `scripts/bench/bench_tool_stamp_reassert.py` is the measured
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


def _entries(root):
    return bb.event_entries(bb.board_paths(str(root)))


def test_direct_stamp_clears_only_its_retired_marker(tmp_path):
    root = str(tmp_path)
    bb.stamp_tool_event(root, "Edit", "docs/old.md")
    bb.stamp_tool_event(root, "Bash", "scripts/a.py")
    bb.write_key(root, "old", "v")
    bb.retire(root, "last_tool.Edit", reason="old edit")
    bb.retire(root, "last_tool.Bash", reason="old bash")
    bb.retire(root, "old", reason="old key")
    ack = bb.stamp_tool_event(root, "Edit", "docs/new.md")
    assert ack == {"ok": True, "touched": 0, "canvases": []}
    board = bb.read_board(root)
    assert board["keys"]["last_tool.Edit"]["value"] == "docs/new.md"
    assert "last_tool.Edit" not in board["retired"]
    assert set(board["retired"]) == {"last_tool.Bash", "old"}


def test_watched_touch_reasserts_and_survives_rebuild(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_watch(root, "c", "docs/")
    bb.stamp_tool_event(root, "Edit", "docs/old.md")
    bb.retire(root, "last_tool.Edit", reason="old")
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(root, "Edit", " docs/a.md ",
                              hook_event="PostToolUse",
                              _only_if_watched=True)
    assert ack == {"ok": True, "touched": 1, "canvases": ["c"]}
    assert [e["event"] for e in _entries(root)[mark:]] == [
        "tool", "canvas_touch"]
    board = bb.read_board(root)
    assert "last_tool.Edit" not in board["retired"]
    assert board["keys"]["last_tool.Edit"]["value"] == "docs/a.md"
    assert board["keys"]["last_tool.Edit"]["hook_event"] == "PostToolUse"
    assert board["canvases"]["c"]["cells"]["docs/a.md"]["content"] == (
        "Edit: a.md")
    bb.rebuild(root)
    rebuilt = bb.read_board(root)
    assert rebuilt["keys"]["last_tool.Edit"] == board["keys"]["last_tool.Edit"]
    assert rebuilt["retired"] == {}
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_blank_target_after_retirement_keeps_marker_untouched(tmp_path):
    root = str(tmp_path)
    bb.stamp_tool_event(root, "Edit", "docs/old.md")
    bb.retire(root, "last_tool.Edit", reason="old")
    mark = len(_entries(root))
    assert bb.stamp_tool_event(root, "Edit", "   ") == {
        "ok": True, "touched": 0}
    board = bb.read_board(root)
    assert len(_entries(root)) == mark
    assert board["retired"]["last_tool.Edit"]["reason"] == "old"
    assert board["keys"]["last_tool.Edit"]["value"] == "docs/old.md"
