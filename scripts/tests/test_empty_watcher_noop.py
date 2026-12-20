"""E-387: recording an empty watcher appends no event and is refused.

The bench `scripts/bench/bench_empty_watcher_noop.py` is the measured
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


def test_blank_watcher_is_refused_without_event(tmp_path):
    root = str(tmp_path)
    bb.record_watcher(root, "w1")
    n = _events(root)
    for value in ("", "   "):
        ack = bb.record_watcher(root, value)
        assert ack["ok"] is False and "error" in ack
    assert _events(root) == n
    assert list(bb.read_board(root)["watchers"]) == ["w1"]


def test_named_watcher_appends_and_replays(tmp_path):
    root = str(tmp_path)
    n = _events(root)
    ack = bb.record_watcher(root, "  worker  ")
    assert ack == {"ok": True, "watcher": "worker"}
    assert _events(root) == n + 1
    before = dict(bb.read_board(root)["watchers"])
    assert list(before) == ["worker"]
    bb.rebuild(root)
    assert bb.read_board(root)["watchers"] == before
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
