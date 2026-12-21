"""E-418: unlink refuses blank endpoints and the CLI reports refusals.

The bench `scripts/bench/bench_unlink_blank_endpoint_refusal.py` is the
measured contract; these tests pin the same rule on the live engine and CLI.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"
CLI = PLUGIN / "hooks" / "scripts" / "blackboard.py"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def _run_cli(root, *args):
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    proc = subprocess.run(
        [sys.executable, str(CLI), *args, "--project-root", str(root)],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        env=env,
    )
    return proc.returncode, json.loads(proc.stdout.strip() or "{}")


def _events(root, kind=None):
    rows = bb.event_entries(bb.board_paths(root))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def test_unlink_refuses_blank_endpoints_without_events(tmp_path):
    root = str(tmp_path)
    bb.link(root, "a", "b", relation="owns")
    before = len(_events(root))
    error = {"ok": False, "error": "unlink needs --a and --b"}
    for a, b in (("", ""), (None, None), ("   ", "   "),
                 ("", "b"), ("a", "   ")):
        assert bb.unlink(root, a, b) == error
    assert bb.read_board(root)["links"][0]["relation"] == "owns"
    assert len(_events(root)) == before
    assert bb.unlink(root, " a ", " b ", relation=" owns ") == {
        "ok": True, "removed": 1}
    assert bb.read_board(root)["links"] == []
    assert bb.unlink(root, "a", "b") == {"ok": True, "removed": 0}


def test_unlink_cli_exits_nonzero_on_blank_refusal(tmp_path):
    root = str(tmp_path)
    bb.link(root, "x", "y", relation="owns")
    rc, ack = _run_cli(root, "unlink", "--a", "", "--b", "y")
    assert rc == 1 and ack == {"ok": False, "error": "unlink needs --a and --b"}
    assert len(bb.read_board(root)["links"]) == 1
    rc, ack = _run_cli(root, "unlink", "--a", "x", "--b", "y",
                       "--relation", "owns")
    assert rc == 0 and ack == {"ok": True, "removed": 1}
    rc, ack = _run_cli(root, "unlink", "--a", "x", "--b", "y",
                       "--relation", "owns")
    assert rc == 0 and ack == {"ok": True, "removed": 0}
    assert bb.read_board(root)["links"] == []
    bb.rebuild(root)
    assert bb.read_board(root)["links"] == []
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
