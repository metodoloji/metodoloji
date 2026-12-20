"""E-381: no-op board mutations append no event to the log.

The bench `scripts/bench/bench_noop_event_log.py` is the measured contract;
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


def test_duplicate_subscribe_unsubscribe_unlink_do_not_append(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "a", "v")
    bb.write_key(root, "b", "v")
    bb.link(root, "a", "b")
    bb.subscribe(root, "w", "notes.*", channel="notes")
    n = _events(root)
    again = bb.subscribe(root, "w", "notes.*", channel="notes")
    assert again["created"] is False
    assert bb.unsubscribe(root, "w", "absent.*")["removed"] == 0
    assert bb.unlink(root, "a", "missing")["removed"] == 0
    assert _events(root) == n


def test_noop_canvas_focus_watch_and_move_do_not_append(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "m", grid="8x4")
    bb.canvas_set(root, "m", "A1", "hi")
    bb.canvas_watch(root, "m", "docs/")
    bb.canvas_focus(root, "m")
    n = _events(root)
    assert bb.canvas_focus(root, "m")["hot_canvas"] == "m"
    assert bb.canvas_watch(root, "m", "docs/")["watch"] == ["docs/"]
    assert bb.canvas_watch(root, "m", "other/", remove=True)["watch"] == ["docs/"]
    assert bb.canvas_move(root, "m", "A1", "A1")["moved"] is False
    assert bb.canvas_move(root, "m", "zz", "B2")["moved"] is False
    assert _events(root) == n
    bb.canvas_focus(root, None)
    n = _events(root)
    bb.canvas_focus(root, None)
    assert _events(root) == n


def test_real_mutations_still_append_one_event(tmp_path):
    root = str(tmp_path)
    n = _events(root)
    assert bb.subscribe(root, "w", "notes.*")["created"] is True
    assert _events(root) == n + 1
    n = _events(root)
    assert bb.unsubscribe(root, "w", "notes.*")["removed"] == 1
    assert _events(root) == n + 1
    bb.canvas_create(root, "m", grid="8x4")
    bb.canvas_set(root, "m", "A1", "hi")
    n = _events(root)
    ack = bb.canvas_move(root, "m", "A1", "B2")
    assert ack["moved"] is True and _events(root) == n + 1
