"""E-395: blank optional target and relation arguments normalize like omitted ones.

The bench `scripts/bench/bench_blank_optional_arguments.py` is the measured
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


def test_blank_unlink_relation_acts_as_omitted_relation(tmp_path):
    root = str(tmp_path)
    bb.link(root, "a", "b", "r1")
    bb.link(root, "a", "b", "r2")
    n = _events(root)
    ack = bb.unlink(root, "a", "b", relation="   ")
    assert ack == {"ok": True, "removed": 2}
    assert _events(root) == n + 1
    assert bb.read_board(root)["links"] == []
    bb.rebuild(root)
    assert bb.read_board(root)["links"] == []
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_blank_unlink_on_absent_edge_is_noop(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    n = _events(root)
    assert bb.unlink(root, "x", "y", relation="   ") == {"ok": True, "removed": 0}
    assert _events(root) == n


def test_whitespace_hot_and_canvas_focus_clear_focus(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v", hot=True)
    bb.canvas_create(root, "c", focus=True)
    assert bb.set_hot(root, "   ") == {"ok": True, "hot": None}
    assert bb.read_board(root)["hot"] is None
    assert bb.read_board(root)["hot_canvas"] == "c"
    assert bb.canvas_focus(root, "   ") == {"ok": True, "hot_canvas": None}
    assert bb.read_board(root)["hot_canvas"] is None


def test_whitespace_focus_when_unfocused_appends_no_event(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    bb.canvas_create(root, "c")
    n = _events(root)
    assert bb.set_hot(root, "   ") == {"ok": True, "hot": None}
    assert bb.canvas_focus(root, "   ") == {"ok": True, "hot_canvas": None}
    assert _events(root) == n


def test_real_focus_and_relation_calls_preserved(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    bb.canvas_create(root, "c")
    assert bb.link(root, "k", "c", relation="  owns  ")["relation"] == "owns"
    assert bb.set_hot(root, "k") == {"ok": True, "hot": "k"}
    assert bb.set_hot(root, None) == {"ok": True, "hot": None}
    assert bb.canvas_focus(root, "c") == {"ok": True, "hot_canvas": "c"}
    assert bb.canvas_focus(root, None) == {"ok": True, "hot_canvas": None}
    assert bb.unlink(root, "k", "c", relation=" owns ") == {"ok": True, "removed": 1}
