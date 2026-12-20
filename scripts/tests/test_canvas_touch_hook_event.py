"""E-409: canvas touch forwards its hook-event phase and the stamp normalizes it.

The bench `scripts/bench/bench_canvas_touch_hook_event.py` is the measured
contract; these tests pin the same rule on the live engine and CLI.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import sys
from types import SimpleNamespace

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "bb_cli_e409_test", PLUGIN / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


def _cli_touch(root, path, *, tool="Edit", hook_event=""):
    args = SimpleNamespace(project_root=str(root), action="touch", path=path,
                           tool=tool, hook_event=hook_event)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.cmd_canvas(args)
    return json.loads(buf.getvalue())


def _watched(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_watch(root, "c", "docs/")
    return root


def _tools(root):
    return [e for e in bb.event_entries(bb.board_paths(root))
            if e.get("event") == "tool"]


def test_cli_touch_records_and_replays_hook_event(tmp_path):
    root = _watched(tmp_path)
    ack = _cli_touch(root, "docs/a.md", hook_event="PostToolUse")
    assert ack == {"ok": True, "touched": 1, "canvases": ["c"]}
    board = bb.read_board(root)
    assert board["keys"]["last_tool.Edit"]["hook_event"] == "PostToolUse"
    assert _tools(root)[0]["hook_event"] == "PostToolUse"
    assert board["canvases"]["c"]["cells"]["docs/a.md"]["content"] == "Edit: a.md"

    bb.rebuild(root)
    rebuilt = bb.read_board(root)
    assert rebuilt["keys"]["last_tool.Edit"]["hook_event"] == "PostToolUse"
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_cli_touch_normalizes_blank_padded_and_overlong_phases(tmp_path):
    root = _watched(tmp_path)
    _cli_touch(root, "docs/a.md", hook_event="   ")
    board = bb.read_board(root)
    assert "hook_event" not in board["keys"]["last_tool.Edit"]
    assert "hook_event" not in _tools(root)[-1]

    _cli_touch(root, "docs/a.md", hook_event="  PreToolUse  ")
    board = bb.read_board(root)
    assert board["keys"]["last_tool.Edit"]["hook_event"] == "PreToolUse"
    assert _tools(root)[-1]["hook_event"] == "PreToolUse"

    _cli_touch(root, "docs/a.md", hook_event="  " + "p" * 60 + "  ")
    board = bb.read_board(root)
    assert board["keys"]["last_tool.Edit"]["hook_event"] == "p" * 40
    assert _tools(root)[-1]["hook_event"] == "p" * 40


def test_direct_canvas_touch_forwards_phase_and_preserves_noop(tmp_path):
    root = _watched(tmp_path)
    unmatched = bb.canvas_touch(root, "other/a.md", tool="Edit",
                                hook_event="PostToolUse")
    assert unmatched == {"ok": True, "touched": 0, "canvases": []}
    assert bb.read_board(root)["keys"] == {}
    assert _tools(root) == []

    assert bb.canvas_touch(root, "   ") == {
        "ok": False, "error": "canvas-touch needs --path"}

    matched = bb.canvas_touch(root, "docs/a.md", tool="Edit",
                              hook_event="PostToolUse")
    assert matched == {"ok": True, "touched": 1, "canvases": ["c"]}
    board = bb.read_board(root)
    assert board["keys"]["last_tool.Edit"]["hook_event"] == "PostToolUse"
    assert _tools(root)[0]["hook_event"] == "PostToolUse"
