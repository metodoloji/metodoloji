"""E-384: repeated retirement of an already-retired target is a no-op.

The bench `scripts/bench/bench_retire_repeat_noop.py` is the measured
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


def test_repeat_retire_key_is_noop_and_keeps_marker(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    bb.retire(root, "k", reason="first")
    marker = bb.retired_map(root)["k"]
    n = _events(root)
    alerts = [a for a in bb.pending_alerts(root, "session")
              if a.get("kind") == "retired"]
    ack = bb.retire(root, "k", reason="second")
    assert ack["ok"] is True and ack.get("duplicate") is True
    assert _events(root) == n
    assert bb.retired_map(root)["k"] == marker
    assert len([a for a in bb.pending_alerts(root, "session")
                if a.get("kind") == "retired"]) == len(alerts)


def test_repeat_retire_handoff_and_canvas_are_noop(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "E-900", "v", type_="state")
    bb.post_handoff(root, "check-implementation-readiness", "E-900", "ready")
    bb.retire(root, "handoff.check-implementation-readiness", reason="done")
    aid = [a for a in bb.read_board(root)["alerts"]
           if a.get("kind") == "handoff"][0]["id"]
    n = _events(root)
    assert bb.retire(root, aid, reason="again")["ok"] is True
    assert bb.retire(root, "handoff.check-implementation-readiness",
                     reason="again")["ok"] is True
    assert _events(root) == n
    assert bb.pending_handoffs(root, "check-implementation-readiness") == []

    bb.canvas_create(root, "m", grid="8x4")
    bb.retire(root, "m", reason="old")
    marker = bb.retired_map(root)["m"]
    n = _events(root)
    assert bb.retire(root, "m", reason="new")["ok"] is True
    assert _events(root) == n
    assert bb.retired_map(root)["m"] == marker


def test_reasserted_key_can_be_retired_fresh(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    bb.retire(root, "k", reason="old")
    bb.write_key(root, "k", "v2")
    assert "k" not in bb.retired_map(root)
    n = _events(root)
    ack = bb.retire(root, "k", reason="new")
    assert ack["ok"] is True and not ack.get("duplicate")
    assert _events(root) == n + 2  # retire event + retired session alert
    assert bb.retired_map(root)["k"]["reason"] == "new"
