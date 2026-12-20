"""E-392: canvas_touch with no matching watched canvas is a silent no-op.

The bench `scripts/bench/bench_unmatched_canvas_touch_noop.py` is the measured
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


def test_unmatched_canvas_touch_appends_no_event_or_stamp(tmp_path):
    root = str(tmp_path)
    assert bb.canvas_touch(root, "docs/a.md") == {
        "ok": True, "touched": 0, "canvases": []}
    assert _events(root) == 0
    assert bb.read_board(root)["keys"] == {}
    bb.canvas_create(root, "c")
    bb.canvas_watch(root, "c", "docs/")
    n = _events(root)
    assert bb.canvas_touch(root, "src/a.py", tool="dev")["touched"] == 0
    assert _events(root) == n
    assert "last_tool.dev" not in bb.read_board(root)["keys"]
    assert bb.read_canvas(root, "c")["cells"] == {}


def test_retired_only_watch_does_not_feed_or_stamp(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "m")
    bb.canvas_watch(root, "m", "docs/")
    bb.retire(root, "m", reason="done")
    n = _events(root)
    out = bb.canvas_touch(root, "docs/a.md", tool="dev")
    assert out["touched"] == 0 and out["canvases"] == []
    assert _events(root) == n
    assert "last_tool.dev" not in bb.read_board(root)["keys"]
    assert bb.read_canvas(root, "m")["cells"] == {}


def test_matching_touch_still_stamps_and_replays(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    bb.canvas_watch(root, "c", "docs/")
    n = _events(root)
    out = bb.canvas_touch(root, "docs/a.md", tool="dev")
    assert out == {"ok": True, "touched": 1, "canvases": ["c"]}
    assert _events(root) == n + 2
    board = bb.read_board(root)
    assert board["keys"]["last_tool.dev"]["value"] == "docs/a.md"
    cell = bb.read_canvas(root, "c")["cells"]["docs/a.md"]
    assert cell["kind"] == "auto" and cell["content"] == "dev: a.md"
    before_keys = bb.read_board(root)["keys"]
    before_cells = bb.read_canvas(root, "c")["cells"]
    bb.rebuild(root)
    assert bb.read_board(root)["keys"] == before_keys
    assert bb.read_canvas(root, "c")["cells"] == before_cells
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_direct_stamp_tool_event_still_stamps_without_watchers(tmp_path):
    root = str(tmp_path)
    bb.stamp_tool_event(root, "file_editor", "docs/a.md")
    board = bb.read_board(root)
    assert board["keys"]["last_tool.file_editor"]["value"] == "docs/a.md"
    assert bb.canvas_touch(root, "   ")["ok"] is False
