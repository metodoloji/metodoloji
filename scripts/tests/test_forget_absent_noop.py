"""E-386: forgetting an absent key is a no-op.

The bench `scripts/bench/bench_forget_absent_noop.py` is the measured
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


def test_forgetting_absent_and_repeated_key_appends_no_event(tmp_path):
    root = str(tmp_path)
    n = _events(root)
    ack = bb.forget_key(root, "ghost")
    assert ack["ok"] is True and ack["removed"] is False
    assert _events(root) == n
    bb.write_key(root, "a", "v")
    bb.forget_key(root, "a")
    n = _events(root)
    assert bb.forget_key(root, "a")["removed"] is False
    assert _events(root) == n


def test_forget_still_drops_marker_witness_and_orphan_links(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "r", "v")
    bb.retire(root, "r", reason="done")
    bb.forget_key(root, "r")
    bb.retire(root, "r", reason="marker only")
    n = _events(root)
    assert bb.forget_key(root, "r")["ok"] is True
    assert _events(root) == n + 1
    assert "r" not in bb.retired_map(root)
    n = _events(root)
    assert bb.forget_key(root, "r")["ok"] is True
    assert _events(root) == n

    bb.write_key(root, "b", "v")
    bb.link(root, "ghost", "b", "relates")
    n = _events(root)
    assert bb.forget_key(root, "ghost")["ok"] is True
    assert _events(root) == n + 1
    assert bb.read_board(root)["links"] == []


def test_forget_protected_keys_still_refused(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "hot", "v", hot=True)
    n = _events(root)
    assert bb.forget_key(root, "status")["ok"] is False
    assert bb.forget_key(root, "hot")["ok"] is False
    assert _events(root) == n
