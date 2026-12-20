"""E-394: a no-op mutation leaves the snapshot and board updated stamp untouched.

The bench `scripts/bench/bench_noop_snapshot_write.py` is the measured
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


def _snap(root) -> bytes:
    return pathlib.Path(bb.board_paths(str(root))["snapshot"]).read_bytes()


def test_noop_subscribe_and_canvas_do_not_rewrite_snapshot(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    bb.subscribe(root, "w", "k*")
    bb.canvas_create(root, "c")
    bb.canvas_set(root, "c", "A", "x", x=1, y=2)
    bb.retire(root, "old", reason="x")
    updated = bb.read_board(root)["updated"]
    snap = _snap(root)
    n = _events(root)
    assert bb.subscribe(root, "w", "k*")["created"] is False
    assert bb.canvas_set(root, "c", "A", "x", x=1, y=2)["ok"] is True
    assert bb.canvas_create(root, "c")["existed"] is True
    assert bb.retire(root, "old", reason="x")["duplicate"] is True
    assert bb.forget_key(root, "absent")["removed"] is False
    assert bb.set_hot(root, None)["hot"] is None
    assert _events(root) == n
    assert bb.read_board(root)["updated"] == updated
    assert _snap(root) == snap


def test_noop_list_edits_do_not_rewrite_snapshot(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    bb.list_clear(root, "L")
    updated = bb.read_board(root)["updated"]
    snap = _snap(root)
    n = _events(root)
    assert bb.list_remove(root, "L", item="absent")["removed"] == 0
    assert bb.list_clear(root, "L")["cleared"] == 0
    assert _events(root) == n
    assert bb.read_board(root)["updated"] == updated
    assert _snap(root) == snap


def test_real_mutation_still_advances_and_persists(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    updated = bb.read_board(root)["updated"]
    snap = _snap(root)
    n = _events(root)
    assert bb.write_key(root, "k", "v2")["ok"] is True
    assert _events(root) == n + 1
    assert bb.read_board(root)["updated"] > updated
    assert _snap(root) != snap
    before = bb.read_board(root)
    bb.rebuild(root)
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
    assert bb.read_board(root)["keys"] == before["keys"]
