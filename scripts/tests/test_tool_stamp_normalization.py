"""E-401: stamp_tool_event normalizes its tool name and target like canvas_touch.

The bench `scripts/bench/bench_tool_stamp_normalization.py` is the measured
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


def test_whitespace_tool_name_refused_without_event(tmp_path):
    root = str(tmp_path)
    ack = bb.stamp_tool_event(root, "   ", "docs/a.md")
    assert ack == {"ok": True, "touched": 0}
    assert _entries(root) == []
    assert bb.read_board(root)["keys"] == {}


def test_padded_tool_and_target_trim_in_event_and_stamp(tmp_path):
    root = str(tmp_path)
    bb.stamp_tool_event(root, "  Edit  ", "  docs/a.md  ")
    board = bb.read_board(root)
    assert list(board["keys"]) == ["last_tool.Edit"]
    assert board["keys"]["last_tool.Edit"]["value"] == "docs/a.md"
    tool_events = [e for e in _entries(root) if e.get("event") == "tool"]
    assert len(tool_events) == 1
    assert tool_events[0]["tool"] == "Edit"
    assert tool_events[0]["target"] == "docs/a.md"


def test_padded_tool_matches_watched_canvas_prefix(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_watch(root, "c", "docs/")
    out = bb.stamp_tool_event(root, "  Edit  ", "  docs/a.md  ",
                              _only_if_watched=True)
    assert out["touched"] == 1 and out["canvases"] == ["c"]
    cell = bb.read_board(root)["canvases"]["c"]["cells"]["docs/a.md"]
    assert cell["content"] == "Edit: a.md"


def test_hook_phase_survives_rebuild_after_padded_tool(tmp_path):
    root = str(tmp_path)
    bb.stamp_tool_event(root, "  Edit  ", "docs/a.md", hook_event="PostToolUse")
    bb.rebuild(root)
    stamp = bb.read_board(root)["keys"]["last_tool.Edit"]
    assert stamp["hook_event"] == "PostToolUse"
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
