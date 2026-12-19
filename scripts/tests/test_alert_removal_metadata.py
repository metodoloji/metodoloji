"""E-342: alerts that leave the board drop their freshness metadata.

The bench `scripts/bench/bench_alert_removal_metadata.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import time

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def test_consume_removes_alert_witness_and_retired_marker(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(
        ["git", "-C", str(tmp_path), "-c", "user.email=t@e.invalid",
         "-c", "user.name=t", "commit", "-q", "-m", "base"], check=True,
        stdin=subprocess.DEVNULL)
    ack = bb.post_alert(str(tmp_path), "handoff.test", "handoff", "E-999: x")
    aid = ack["id"]
    bb.retire(str(tmp_path), aid, reason="withdrawn")
    bb.consume_alerts(str(tmp_path), "handoff.test")
    board = bb.read_board(str(tmp_path))
    assert aid not in board["witness"]
    assert aid not in board["retired"]


def test_ttl_cleanup_removes_expired_alert_metadata(tmp_path):
    board = bb._empty_board()
    old = 1.0
    now = time.time()
    board["alerts"] = [{"id": "aexpired", "channel": "handoff.test",
                        "kind": "handoff", "text": "E-1: old", "ts": old}]
    board["witness"] = {"aexpired": {"commit": "abc", "tree": "t",
                                     "scope": "s", "ts": old}}
    board["retired"] = {"aexpired": {"reason": "withdrawn", "ts": old}}
    board["alerts"].append({"id": "aalive", "channel": "session", "kind": "info",
                            "text": "alive", "ts": now})
    board["witness"]["aalive"] = {"commit": "abc", "tree": "t",
                                  "scope": "s", "ts": now}
    bb._cleanup_stale_handoffs(board)
    assert "aexpired" not in board["witness"]
    assert "aexpired" not in board["retired"]
    assert "aalive" in board["witness"]
