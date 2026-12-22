"""E-436: orient's hand-off peek prints a runnable plugin-anchored command.

The bench `scripts/bench/bench_orient_handoff_peek_anchoring.py` is the
measured contract; these tests pin the same rule on the shipped orient module.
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
SCRIPTS = PLUGIN / "hooks" / "scripts"
ANCHOR = str(SCRIPTS / "blackboard.py")

for path in (ENGINE, SCRIPTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from modules import blackboard as bb  # noqa: E402
import orient  # noqa: E402


def _commands(text: str) -> list[str]:
    return re.findall(r"`([^`]+)`", text)


def _run(command: str, cwd=None) -> dict:
    proc = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd) if cwd else None,
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout.strip() or "{}")


def test_handoff_peek_is_anchored_runnable_and_read_only(tmp_path):
    root = str(tmp_path)
    bb.post_handoff(root, "ux", "prd.mailjs", "PRD final — wizard")
    events = pathlib.Path(bb.board_paths(root)["events"])
    before = events.read_bytes()
    digest = orient.handoff_digest(tmp_path)
    assert events.read_bytes() == before
    peek = digest["waiting"]["ux"]["peek"]
    assert peek.startswith("python3 " + ANCHOR + " ")
    assert " handoffs " in peek and "--skill ux" in peek
    assert f"--project-root {root}" in peek
    assert len(bb.pending_handoffs(root, "ux")) == 1
    rebuilt = orient.build(tmp_path)
    assert rebuilt["handoffs"]["waiting"]["ux"]["peek"] == peek
    step_hits = [s for s in rebuilt["next_steps"]
                 if "unclaimed hand-off for ux" in s]
    assert len(step_hits) == 1
    assert _commands(step_hits[0]) == [peek]
    assert "blackboard.py" not in step_hits[0].replace(peek, "")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert _run(peek, cwd=elsewhere)["handoffs"][0]["text"].startswith("prd.mailjs:")
    assert not (elsewhere / ".metodoloji").exists()
    assert events.read_bytes() == before
    assert len(bb.pending_handoffs(root, "ux")) == 1


def test_human_digest_prints_the_anchored_peek(tmp_path):
    root = str(tmp_path)
    bb.post_handoff(root, "ux", "prd.mailjs", "PRD final — wizard")
    peek = orient.handoff_digest(tmp_path)["waiting"]["ux"]["peek"]
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "orient.py"),
         "--project-root", root],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = [ln.strip() for ln in proc.stdout.splitlines()
             if ln.strip().startswith("peek:")]
    assert lines == [f"peek: {peek}"]


def test_no_waiting_handoff_emits_no_peek(tmp_path):
    root = str(tmp_path)
    digest = orient.handoff_digest(tmp_path)
    assert digest == {"available": True, "waiting": {}, "total": 0}
    built = orient.build(tmp_path)
    assert not [s for s in built["next_steps"]
                if "unclaimed hand-off" in s]
