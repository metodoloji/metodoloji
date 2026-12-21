"""E-425: stamp_tool_event ignores a blank target like a blank tool name.

The bench `scripts/bench/bench_tool_stamp_blank_target.py` is the measured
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


def test_blank_targets_append_no_event_key_or_cell(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_watch(root, "c", "docs/")
    bb.stamp_tool_event(root, "Edit", "docs/original.md")
    before = len(_entries(root))
    cells_before = bb.read_board(root)["canvases"]["c"]["cells"]
    for target in ("", "   ", "\t\n", None):
        assert bb.stamp_tool_event(root, "Edit", target) == {
            "ok": True, "touched": 0}
    assert bb.stamp_tool_event(root, "Edit", "   ", _only_if_watched=True)[
        "touched"] == 0
    board = bb.read_board(root)
    assert board["keys"]["last_tool.Edit"]["value"] == "docs/original.md"
    assert board["canvases"]["c"]["cells"] == cells_before
    assert len(_entries(root)) == before


def test_real_stamps_and_rebuild_stay_intact(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_watch(root, "c", "docs/")
    direct = bb.stamp_tool_event(root, "bash", "anything.txt")
    assert direct == {"ok": True, "touched": 0, "canvases": []}
    assert bb.read_board(root)["keys"]["last_tool.bash"]["value"] == "anything.txt"
    touch = bb.stamp_tool_event(root, "Edit", " docs/a.md ",
                                hook_event="PostToolUse",
                                _only_if_watched=True)
    assert touch["touched"] == 1 and touch["canvases"] == ["c"]
    assert bb.stamp_tool_event(root, "Edit", "   ") == {
        "ok": True, "touched": 0}
    board = bb.read_board(root)
    assert board["keys"]["last_tool.Edit"]["value"] == "docs/a.md"
    assert board["keys"]["last_tool.Edit"]["hook_event"] == "PostToolUse"
    bb.rebuild(root)
    rebuilt = bb.read_board(root)
    assert rebuilt["keys"]["last_tool.Edit"] == board["keys"]["last_tool.Edit"]
    assert rebuilt["canvases"]["c"]["cells"] == board["canvases"]["c"]["cells"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
