"""E-435: orient's board next steps print runnable plugin-anchored commands.

The bench `scripts/bench/bench_orient_board_remedy_anchoring.py` is the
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


def _commands(step: str) -> list[str]:
    return re.findall(r"`([^`]+)`", step)


def _steps(root) -> list[str]:
    return list(orient.build(pathlib.Path(root)).get("next_steps") or [])


def _run(command: str, cwd=None) -> dict:
    proc = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd) if cwd else None,
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout.strip() or "{}")


def _stale_board(root) -> None:
    bb.write_key(str(root), "status", "complete", type_="state")
    bb.write_key(str(root), "ux.mailjs", "discovery started")
    bb.set_hot(str(root), "ux.mailjs")


def test_status_stale_step_prints_anchored_command_that_clears_itself(tmp_path):
    root = str(tmp_path)
    _stale_board(root)
    events = pathlib.Path(bb.board_paths(root)["events"])
    before = events.read_bytes()
    digest = orient.build(tmp_path)
    assert events.read_bytes() == before
    assert digest["board"]["status_stale"] is True
    hits = [s for s in _steps(root) if "board focus says 'complete'" in s]
    assert len(hits) == 1
    commands = _commands(hits[0])
    assert len(commands) == 1
    assert commands[0].startswith("python3 " + ANCHOR + " ")
    assert " write " in commands[0]
    assert "--value in-progress" in commands[0]
    assert "--type state" in commands[0]
    assert f"--project-root {root}" in commands[0]
    assert "blackboard.py" not in hits[0].replace(commands[0], "")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert _run(commands[0], cwd=elsewhere)["ok"] is True
    entry = bb.read_board(root)["keys"]["status"]
    assert entry["value"] == "in-progress" and entry["type"] == "state"
    assert orient.build(tmp_path)["board"]["status_stale"] is False
    assert not [s for s in _steps(root) if "board focus says" in s]


def test_hot_dangling_step_prints_anchored_hot_clear(tmp_path):
    root = str(tmp_path)
    (tmp_path / "docs" / "experiments").mkdir(parents=True)
    bb.write_key(root, "E-001", "in-progress: H-001 x", type_="state")
    bb.write_key(root, "status", "in-progress", type_="state")
    bb.set_hot(root, "E-001")
    hits = [s for s in _steps(root) if "hot run 'E-001'" in s]
    assert len(hits) == 1
    commands = _commands(hits[0])
    assert len(commands) == 1
    assert commands[0].startswith("python3 " + ANCHOR + " hot --clear ")
    assert f"--project-root {root}" in commands[0]
    assert _run(commands[0])["ok"] is True
    digest = orient.build(tmp_path)
    assert digest["board"]["hot_dangling"] is False
    assert digest["board"]["hot"] is None


def test_no_orient_board_command_is_bare(tmp_path):
    root = str(tmp_path)
    _stale_board(root)
    commands = [c for s in _steps(root) for c in _commands(s)]
    assert any(" write --key status" in c for c in commands)
    assert all(ANCHOR in c for c in commands)
    assert not [c for c in commands
                if c.startswith(("blackboard.py ", "write ", "hot "))]
