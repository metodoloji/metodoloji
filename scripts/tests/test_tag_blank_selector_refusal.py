"""E-417: remove_tag refuses blank tags and tag CLI commands report refusals.

The bench `scripts/bench/bench_tag_blank_selector_refusal.py` is the measured
contract; these tests pin the same rule on the live engine and CLI.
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


def test_remove_tag_refuses_blank_tags_without_events(tmp_path):
    root = str(tmp_path)
    bb.add_tag(root, "crm")
    before = len(_events(root))
    error = {"ok": False, "error": "empty tag"}
    for bad in ("", None, "   "):
        assert bb.remove_tag(root, bad) == error
    assert bb.read_board(root)["tags"] == ["crm"]
    assert len(_events(root)) == before
    assert bb.remove_tag(root, " crm ") == {"ok": True, "tag": "crm"}
    assert bb.remove_tag(root, "crm") == {"ok": True, "tag": "crm",
                                          "absent": True}
    assert bb.read_board(root)["tags"] == []


def test_tag_cli_exits_nonzero_on_blank_refusal_and_zero_on_absent_or_dup(tmp_path):
    root = str(tmp_path)
    rc, ack = _run_cli(root, "tag", "--tag", "")
    assert rc == 1 and ack == {"ok": False, "error": "empty tag"}
    rc, ack = _run_cli(root, "untag", "--tag", "   ")
    assert rc == 1 and ack == {"ok": False, "error": "empty tag"}
    assert _events(root) == []
    rc, ack = _run_cli(root, "tag", "--tag", " crm ")
    assert rc == 0 and ack == {"ok": True, "tag": "crm"}
    rc, ack = _run_cli(root, "tag", "--tag", "crm")
    assert rc == 0 and ack == {"ok": True, "tag": "crm", "duplicate": True}
    rc, ack = _run_cli(root, "untag", "--tag", " crm ")
    assert rc == 0 and ack == {"ok": True, "tag": "crm"}
    rc, ack = _run_cli(root, "untag", "--tag", "ghost")
    assert rc == 0 and ack == {"ok": True, "tag": "ghost", "absent": True}
    assert bb.read_board(root)["tags"] == []
    assert [(e["event"], e["tag"]) for e in _events(root)] == [
        ("tag", "crm"), ("untag", "crm")]
    bb.rebuild(root)
    assert bb.read_board(root)["tags"] == []
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
