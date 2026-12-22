"""E-434: the doctor focus-stale warning prints a runnable plugin-anchored write.

The bench `scripts/bench/bench_doctor_focus_stale_remedy.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"
ANCHOR = str(PLUGIN / "hooks" / "scripts" / "blackboard.py")

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def _commands(warning: str) -> list[str]:
    return re.findall(r"`([^`]+)`", warning)


def _warnings(root) -> list[str]:
    doc = bb.doctor(str(root))
    return list(doc.get("warnings") or []) + list(doc.get("signal_warnings") or [])


def _find_warning(root, needle: str) -> str:
    hits = [w for w in _warnings(root) if needle in w]
    assert len(hits) == 1, hits
    return hits[0]


def _run(command: str, root) -> dict:
    proc = subprocess.run(
        shlex.split(command) + ["--project-root", str(root)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout.strip() or "{}")


def _focus_stale(root) -> None:
    bb.write_key(root, "story.1", "working", type_="state", hot=True)
    bb.write_key(root, "status", "complete", type_="state")


def test_focus_stale_warning_prints_runnable_anchored_status_write(tmp_path):
    root = str(tmp_path)
    _focus_stale(root)
    warning = _find_warning(root, "focus says 'complete'")
    commands = _commands(warning)
    assert len(commands) == 1
    assert ANCHOR in commands[0]
    assert " write " in commands[0]
    assert "--key status" in commands[0] and "--value in-progress" in commands[0]
    assert "--type state" in commands[0]
    assert "--key status --value in-progress" not in warning.replace(commands[0], "")
    assert "story.1" in warning and "readers route on status" in warning
    assert _run(commands[0], root)["ok"] is True
    entry = bb.read_board(root)["keys"]["status"]
    assert entry["value"] == "in-progress" and entry["type"] == "state"
    assert bb.read_board(root)["hot"] == "story.1"
    assert not [w for w in _warnings(root) if "focus says 'complete'" in w]
    assert bb.doctor(root)["checks"]["focus"]["status"] == "ok"
    bb.rebuild(root)
    assert bb.read_board(root)["keys"]["status"]["value"] == "in-progress"
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_focus_stale_warning_does_not_fire_for_retired_status_or_healthy_board(tmp_path):
    retired = tmp_path / "retired"
    retired.mkdir()
    _focus_stale(str(retired))
    bb.retire(str(retired), "status", reason="withdrawn")
    doc = bb.doctor(str(retired))
    assert not [w for w in _warnings(retired) if "focus says" in w]
    assert doc["checks"]["focus"]["status"] == "ok"

    healthy = tmp_path / "healthy"
    healthy.mkdir()
    bb.write_key(str(healthy), "k", "v")
    before = pathlib.Path(bb.board_paths(str(healthy))["events"]).read_text(encoding="utf-8")
    clean = bb.doctor(str(healthy))
    after = pathlib.Path(bb.board_paths(str(healthy))["events"]).read_text(encoding="utf-8")
    assert clean["verdict"] == "HEALTHY" and not clean.get("warnings")
    assert before == after
