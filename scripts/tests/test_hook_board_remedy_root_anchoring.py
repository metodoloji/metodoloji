"""E-439: hook-injected blackboard remedies carry the plugin anchor and project root.

The bench `scripts/bench/bench_hook_board_remedy_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live engine.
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

from modules import audit as audit_mod  # noqa: E402
from modules import blackboard as bb  # noqa: E402
from modules import mirror as mir  # noqa: E402
from modules import stop as stop_mod  # noqa: E402


def _commands(text: str) -> list[str]:
    return re.findall(r"`([^`]+)`", text)


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout.strip() or "{}")


def _session_start(root, monkeypatch) -> str:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    return audit_mod.session_start({"cwd": str(root)}).get("additionalContext", "")


def test_session_start_handoff_and_session_alert_commands_carry_root(tmp_path, monkeypatch):
    root = str(tmp_path / "project")
    pathlib.Path(root).mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    bb.post_handoff(root, "ux", "prd.mailjs", "PRD final")
    bb.post_alert(root, "session", "info", "routed notice")
    ctx = _session_start(root, monkeypatch)
    part = ctx.split("PROACTIVE — hand-off waiting:", 1)[1]
    commands = _commands(part)
    peek = [c for c in commands if " handoffs " in c]
    consume = [c for c in commands if " consume " in c and "--channel handoff.ux" in c]
    assert len(peek) == 1 and len(consume) == 1
    assert all(ANCHOR in c and f"--project-root {root}" in c
               for c in peek + consume)
    assert _run(consume[0], cwd)["ok"] is True
    assert not bb.pending_handoffs(root, "ux")
    session_consume = [c for c in _commands(ctx)
                       if " consume " in c and "--channel session" in c]
    assert len(session_consume) == 1
    assert ANCHOR in session_consume[0] and f"--project-root {root}" in session_consume[0]
    assert _run(session_consume[0], cwd)["ok"] is True
    assert not bb.pending_alerts(root, "session")
    assert not (cwd / ".metodoloji").exists()


def test_mirror_relay_note_and_stop_alert_commands_carry_root(tmp_path):
    root = str(tmp_path / "project")
    pathlib.Path(root).mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    bb.post_handoff(root, "dev-story", "story.1-2", "ready")
    note = mir.pending_note(root, to="dev-story")
    commands = _commands(note or "")
    assert len(commands) == 1
    assert ANCHOR in commands[0] and f"--project-root {root}" in commands[0]
    assert "--skill <skill>" in commands[0]
    proc = _run(commands[0].replace("<skill>", "dev-story"), cwd)
    assert proc["handoffs"][0]["text"].startswith("story.1-2:")
    assert not (cwd / ".metodoloji").exists()

    stop_root = str(tmp_path / "stop-project")
    pathlib.Path(stop_root).mkdir()
    bb.post_alert(stop_root, "stop", "info", "blocked on review")
    report = stop_mod.stop({"cwd": stop_root})
    consume = [c for c in _commands(report.get("reason", ""))
               if " consume " in c and "--channel stop" in c]
    assert len(consume) == 1
    assert ANCHOR in consume[0] and f"--project-root {stop_root}" in consume[0]
    assert _run(consume[0], cwd)["ok"] is True
    assert not bb.pending_alerts(stop_root, "stop")
    assert not (cwd / ".metodoloji").exists()
