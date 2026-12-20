"""E-382: no-op canvas edits append no event to the log.

The bench `scripts/bench/bench_canvas_noop_event.py` is the measured contract;
these tests pin the same rule on the live engine.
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


def test_noop_canvas_set_remove_clear_resize_append_no_event(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "m", grid="8x4")
    bb.canvas_set(root, "m", "A1", "hi")
    n = _events(root)
    assert bb.canvas_set(root, "m", "A1", "hi")["cells"] == 1
    assert bb.canvas_set(root, "ghost", "A1", "x")["cells"] == 0
    assert bb.canvas_remove(root, "m", "zz")["ok"] is True
    assert bb.canvas_remove(root, "ghost", "A1")["ok"] is True
    assert bb.canvas_resize(root, "m", "8x4")["grid"] == [8, 4]
    assert bb.canvas_resize(root, "ghost", "8x4")["grid"] == [8, 4]
    assert _events(root) == n
    bb.canvas_clear(root, "m")
    assert bb.canvas_clear(root, "m")["cleared"] == 0
    assert bb.canvas_clear(root, "ghost")["cleared"] == 0
    assert _events(root) == n + 1


def test_existing_active_canvas_create_is_noop_without_focus_change(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "m", grid="8x4")
    n = _events(root)
    ack = bb.canvas_create(root, "m", grid="8x4")
    assert ack["existed"] is True and ack["focused"] is False
    assert _events(root) == n
    bb.canvas_focus(root, "m")
    bb.canvas_create(root, "m", grid="8x4", focus=True)
    n = _events(root)
    bb.canvas_create(root, "m", grid="8x4", focus=True)
    assert _events(root) == n


def test_retired_canvas_create_and_real_edits_still_append(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "m", grid="8x4")
    bb.retire(root, "m", reason="old")
    n = _events(root)
    bb.canvas_create(root, "m", grid="8x4")
    assert _events(root) == n + 1
    bb.canvas_set(root, "m", "A1", "hi")
    n = _events(root)
    bb.canvas_set(root, "m", "A1", "bye")
    assert _events(root) == n + 1
    bb.canvas_clear(root, "m")
    n = _events(root)
    assert bb.canvas_resize(root, "m", "4x4")["grid"] == [4, 4]
    assert _events(root) == n + 1
    n = _events(root)
    assert bb.canvas_create(root, "new", grid="8x4")["existed"] is False
    assert _events(root) == n + 1
