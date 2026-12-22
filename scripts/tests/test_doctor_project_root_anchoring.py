"""E-437: doctor remedies carry the diagnosed project root so they run from any cwd.

The bench `scripts/bench/bench_doctor_project_root_anchoring.py` is the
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

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402


def _commands(warning: str) -> list[str]:
    return re.findall(r"`([^`]+)`", warning)


def _warnings(root) -> list[str]:
    doc = bb.doctor(str(root))
    return list(doc.get("warnings") or []) + list(doc.get("signal_warnings") or [])


def _find_warning(root, needle: str) -> str:
    hits = [w for w in _warnings(root) if needle in w]
    assert len(hits) == 1, hits
    return hits[0]


def _run(command: str, cwd, replacements: dict | None = None) -> dict:
    for old, new in (replacements or {}).items():
        command = command.replace(old, new)
    proc = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout.strip() or "{}")


def test_doctor_commands_carry_plugin_anchor_and_project_root(tmp_path):
    root = str(tmp_path / "project")
    pathlib.Path(root).mkdir()
    bb.write_key(root, "story.1", "working", type_="state", hot=True)
    bb.write_key(root, "status", "complete", type_="state")
    warning = _find_warning(root, "focus says 'complete'")
    commands = _commands(warning)
    assert len(commands) == 1
    assert ANCHOR in commands[0]
    assert f"--project-root {root}" in commands[0]
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    assert _run(commands[0], cwd)["ok"] is True
    entry = bb.read_board(root)["keys"]["status"]
    assert entry["value"] == "in-progress" and entry["type"] == "state"
    assert not [w for w in _warnings(root) if "focus says 'complete'" in w]
    assert not (cwd / ".metodoloji").exists()
    assert not (cwd / ".metodoloji" / "blackboard").exists()


def test_direction_and_tag_remedies_run_from_another_cwd(tmp_path, monkeypatch):
    root = str(tmp_path / "project")
    pathlib.Path(root).mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    bb.write_key(root, "direction", "ship it", type_="direction")
    bb.write_key(root, "story.1", "working", type_="state", hot=True)
    link = [c for c in _commands(_find_warning(root, "direction drift"))
            if " link " in c]
    assert len(link) == 1 and f"--project-root {root}" in link[0]
    assert _run(link[0], cwd)["ok"] is True
    assert bb.doctor(root)["checks"]["direction"]["linked_to_hot"] is True
    bb.add_tag(root, "blocked")
    untag = _commands(_find_warning(root, "blocked"))
    assert len(untag) == 1 and f"--project-root {root}" in untag[0]
    assert _run(untag[0], cwd)["ok"] is True
    assert "blocked" not in bb.read_board(root)["tags"]
    assert not (cwd / ".metodoloji").exists()


def test_remedy_helpers_root_optional_and_anchored(tmp_path):
    root = str(tmp_path)
    obsolete = diag._stale_handoff_remedy(True, project_root=root)
    current = diag._stale_handoff_remedy(False, project_root=root)
    focus = diag._focus_stale_remedy(root)
    plain = diag._stale_handoff_remedy(True)
    assert all(f"--project-root {root}" in c
               for c in _commands(obsolete) + _commands(current) + _commands(focus))
    assert _commands(plain) and all(ANCHOR in c for c in _commands(plain))
    assert all("--project-root" not in c for c in _commands(plain))
