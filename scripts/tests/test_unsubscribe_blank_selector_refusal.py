"""E-419: unsubscribe refuses blank selectors and the CLI reports refusals.

The bench `scripts/bench/bench_unsubscribe_blank_selector_refusal.py` is the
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


def test_unsubscribe_refuses_blank_selectors_without_events(tmp_path):
    root = str(tmp_path)
    bb.subscribe(root, "w", "k*")
    bb.subscribe(root, "w", "k*", channel="notes")
    before = len(_events(root))
    error = {"ok": False,
             "error": "unsubscribe needs --watcher and --pattern"}
    for watcher, pattern in (("", "k*"), (None, "k*"), ("   ", "k*"),
                             ("w", ""), ("w", None), ("w", "   ")):
        assert bb.unsubscribe(root, watcher, pattern) == error
    subs = bb.read_board(root)["subscriptions"]
    assert [(s["watcher"], s["pattern"], s["channel"]) for s in subs] == [
        ("w", "k*", "session"), ("w", "k*", "notes")]
    assert len(_events(root)) == before
    assert bb.unsubscribe(root, " w ", " k* ", channel="notes") == {
        "ok": True, "removed": 1}
    assert bb.unsubscribe(root, "w", "k*", channel="   ") == {
        "ok": True, "removed": 1}
    assert bb.unsubscribe(root, "w", "absent*") == {"ok": True, "removed": 0}


def test_unsubscribe_cli_exits_nonzero_on_blank_refusal(tmp_path):
    root = str(tmp_path)
    bb.subscribe(root, "v", "p*")
    rc, ack = _run_cli(root, "unsubscribe", "--watcher", "",
                       "--pattern", "p*")
    assert rc == 1 and ack == {
        "ok": False, "error": "unsubscribe needs --watcher and --pattern"}
    rc, ack = _run_cli(root, "unsubscribe", "--watcher", "v",
                       "--pattern", "   ")
    assert rc == 1 and ack == {
        "ok": False, "error": "unsubscribe needs --watcher and --pattern"}
    assert len(bb.read_board(root)["subscriptions"]) == 1
    rc, ack = _run_cli(root, "unsubscribe", "--watcher", "v",
                       "--pattern", "p*")
    assert rc == 0 and ack == {"ok": True, "removed": 1}
    rc, ack = _run_cli(root, "unsubscribe", "--watcher", "v",
                       "--pattern", "p*")
    assert rc == 0 and ack == {"ok": True, "removed": 0}
    assert bb.read_board(root)["subscriptions"] == []
    bb.rebuild(root)
    assert bb.read_board(root)["subscriptions"] == []
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
