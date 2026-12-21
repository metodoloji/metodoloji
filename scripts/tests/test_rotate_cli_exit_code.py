"""E-429: the rotate CLI maps a refused rotation ack to a non-zero exit.

The bench `scripts/bench/bench_rotate_cli_exit_code.py` is the measured
contract; these tests pin the same rule on the live CLI and engine.
"""

from __future__ import annotations

import gzip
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


def _run_cli(root):
    proc = subprocess.run(
        [sys.executable, str(CLI), "rotate", "--project-root", str(root)],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"},
    )
    return proc.returncode, json.loads(proc.stdout.strip() or "{}")


def test_rotate_cli_refuses_without_board_or_threshold(tmp_path):
    root = str(tmp_path)
    rc, ack = _run_cli(root)
    assert rc == 1 and ack == {"ok": False, "error": "no event log to rotate"}
    paths = bb.board_paths(root)
    assert not any(os.path.isfile(paths[k]) for k in ("db", "snapshot", "events"))

    bb.write_key(root, "k", "v")
    events = pathlib.Path(paths["events"])
    before = events.read_bytes()
    rc, ack = _run_cli(root)
    assert rc == 1
    assert ack == {"ok": False, "message": "log has 1 events (threshold: 10000)"}
    assert events.read_bytes() == before


def test_rotate_cli_succeeds_at_threshold_and_repeat_refuses(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    events = pathlib.Path(bb.board_paths(root)["events"])
    with events.open("a", encoding="utf-8") as fh:
        for i in range(9999):
            fh.write(json.dumps({"event": "tag", "tag": f"t{i}", "ts": 1}) + "\n")
    rc, ack = _run_cli(root)
    assert rc == 0 and ack["ok"] is True
    assert ack["lines_archived"] == 10000
    with gzip.open(ack["archived_to"], "rt", encoding="utf-8") as fh:
        assert sum(1 for _ in fh) == 10000
    assert events.read_text(encoding="utf-8") == ""
    board = bb.read_board(root)
    assert board["keys"]["k"]["value"] == "v"
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True

    archives = sorted(events.parent.glob("events-*.log.gz"))
    rc, ack = _run_cli(root)
    assert rc == 1
    assert ack == {"ok": False, "message": "log has 0 events (threshold: 10000)"}
    assert sorted(events.parent.glob("events-*.log.gz")) == archives
