"""E-430: doctor stale-handoff warnings print runnable plugin-anchored commands.

The bench `scripts/bench/bench_stale_handoff_remedy_commands.py` is the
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

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402
from modules import freshness as fr  # noqa: E402

RECEIVER = "check-implementation-readiness"


def _git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        timeout=30, stdin=subprocess.DEVNULL)


def _commit(root, message):
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", message)


def _stale_repo(tmp_path, *, obsolete):
    root = tmp_path
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    (root / "lib").mkdir()
    (root / "lib" / "b.py").write_text("# b\n", encoding="utf-8")
    (root / "docs" / "experiments").mkdir(parents=True)
    for key, scope in (("E-900", "src/**"), ("E-901", "lib/**")):
        (root / "docs" / "experiments" / f"{key}.md").write_text(
            f"## Experiment: {key} — fixture\n"
            f"- **Status:** completed\n- **Code Scope:** {scope}\n"
            f"- **Decision:** APPROVED — fixture\n", encoding="utf-8")
    _git(root, "init", "-q")
    _commit(root, "baseline")
    key = "E-900" if obsolete else "E-901"
    bb.post_handoff(str(root), RECEIVER, key, "probe")
    if obsolete:
        (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
        _commit(root, "engine moves on")
    old = bb.time.time() - bb.HANDOFF_SIGNAL_TTL_SECONDS - 7200
    paths = bb.board_paths(str(root))
    events = pathlib.Path(paths["events"])
    lines = []
    for line in events.read_text(encoding="utf-8").splitlines():
        ev = json.loads(line)
        if ev.get("event") == "alert" and ev.get("kind") == "handoff":
            ev["ts"] = old
        lines.append(json.dumps(ev, ensure_ascii=False))
    events.write_text("\n".join(lines) + "\n", encoding="utf-8")
    snap_path = pathlib.Path(paths["snapshot"])
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    for alert in snap.get("alerts", []):
        if alert.get("kind") == "handoff":
            alert["ts"] = old
    snap_path.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    fr.reset_cache()
    return root


def _stale_warning(root):
    warnings = [w for w in bb.doctor(str(root))["warnings"]
                if "STALE hand-off signal(s)" in w]
    assert len(warnings) == 1
    return warnings[0]


def _run(command, root, replacements):
    for old, new in replacements.items():
        command = command.replace(old, new)
    proc = subprocess.run(
        shlex.split(command) + ["--project-root", str(root)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout.strip() or "{}")


def test_obsolete_stale_warning_prints_runnable_handoff_retire(tmp_path):
    root = _stale_repo(tmp_path, obsolete=True)
    warning = _stale_warning(root)
    assert "handoff --retire" not in warning
    commands = re.findall(r"`([^`]+)`", warning)
    assert len(commands) == 1
    assert "blackboard.py handoff-retire" in commands[0]
    assert "--retire" in commands[0] and "--reason" in commands[0]
    ack = _run(commands[0], root, {"<key>": "E-900", "<why>": "obsolete"})
    assert ack["ok"] is True and ack["target"] == "E-900"
    assert bb.pending_handoffs(str(root), RECEIVER) == []
    assert not [w for w in bb.doctor(str(root))["warnings"]
                if "STALE hand-off signal(s)" in w]


def test_current_stale_warning_prints_runnable_handoffs_and_consume(tmp_path):
    root = _stale_repo(tmp_path, obsolete=False)
    warning = _stale_warning(root)
    assert "claim via handoffs --skill" not in warning
    commands = re.findall(r"`([^`]+)`", warning)
    assert len(commands) == 2
    assert "blackboard.py handoffs --skill <downstream>" in commands[0]
    assert "blackboard.py consume --channel handoff.<downstream>" in commands[1]
    listed = _run(commands[0], root, {"<downstream>": RECEIVER})
    assert listed["ok"] is True and listed["handoffs"]
    consumed = _run(commands[1], root, {"<downstream>": RECEIVER})
    assert consumed["ok"] is True
    assert bb.pending_handoffs(str(root), RECEIVER) == []
    assert bb.pending_alerts(str(root), f"handoff.{RECEIVER}") == []
    assert not [w for w in bb.doctor(str(root))["warnings"]
                if "STALE hand-off signal(s)" in w]
