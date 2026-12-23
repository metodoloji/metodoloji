"""E-467: check-plugin §6d init-marker remedies name runnable rooted install commands.

The bench `scripts/bench/bench_check_plugin_init_marker_remedy_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import os
import pathlib
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
SKELETON = PLUGIN / "hooks" / "scripts" / "skeleton.py"
CHECK_PLUGIN = PLUGIN / "scripts" / "check-plugin.sh"

LEGACY = (
    "run /metodoloji:init once",
    "re-run /metodoloji:init --force",
    "or delete the marker",
)
DRIFT = "record skeleton installed but .metodoloji/initialized is missing"


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", "-c", command], capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env())


def _remedy_line(text: str, marker: str = "→ run:") -> str:
    lines = [ln.split(marker, 1)[1].strip() for ln in text.splitlines()
             if marker in ln]
    assert len(lines) == 1, text
    return lines[0]


def test_missing_marker_remedy_is_anchored_and_repairs_from_elsewhere(tmp_path):
    project = tmp_path / "it's my project"
    (project / "docs" / "experiments").mkdir(parents=True)
    template = project / "docs" / "experiments" / "_template.md"
    template.write_text("x\n", encoding="utf-8")
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()

    proc = subprocess.run(
        ["sh", str(CHECK_PLUGIN), "--project-root", str(project)],
        capture_output=True, text=True, timeout=300,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    assert proc.returncode == 1 and DRIFT in proc.stdout
    assert not any(phrase in proc.stdout for phrase in LEGACY)
    command = _remedy_line(proc.stdout)
    assert command == ("python3 " + shlex.quote(str(SKELETON))
                       + " --install --project-root "
                       + shlex.quote(str(project.resolve())))
    assert not list(cwd.iterdir())

    repaired = _run(command, cwd)
    assert repaired.returncode == 0, repaired.stderr
    assert (project / ".metodoloji/initialized").is_file()
    assert template.read_text(encoding="utf-8") == "x\n"
    assert not list(cwd.iterdir())


def test_stale_marker_remedy_repairs_without_rewriting_marker(tmp_path):
    project = tmp_path / "stale project"
    marker = project / ".metodoloji" / "initialized"
    marker.parent.mkdir(parents=True)
    marker.write_text("initialized_at: 2026-01-01T00:00:00Z\n", encoding="utf-8")
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()

    proc = subprocess.run(
        ["sh", str(CHECK_PLUGIN), "--project-root", str(project)],
        capture_output=True, text=True, timeout=300,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    assert proc.returncode == 1
    assert ".metodoloji/initialized present but no skeleton copy found" in proc.stdout
    assert not any(phrase in proc.stdout for phrase in LEGACY)
    command = _remedy_line(proc.stdout, "→ repair:")
    assert command.endswith(
        "--project-root " + shlex.quote(str(project.resolve())))
    repaired = _run(command, cwd)
    assert repaired.returncode == 0, repaired.stderr
    assert (project / "docs/experiments/_template.md").is_file()
    assert marker.read_text(encoding="utf-8") == (
        "initialized_at: 2026-01-01T00:00:00Z\n")
    assert not list(cwd.iterdir())


def test_print_install_command_quotes_relative_spaced_root(tmp_path):
    project = tmp_path / "my workspace" / "project"
    project.mkdir(parents=True)
    proc = subprocess.run(
        [sys.executable, str(SKELETON), "--print-install-command",
         "--project-root", "my workspace/project"],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(tmp_path), env=_env())
    assert proc.returncode == 0, proc.stderr
    command = proc.stdout.strip()
    assert command == ("python3 " + shlex.quote(str(SKELETON))
                       + " --install --project-root "
                       + shlex.quote(str(project.resolve())))
    assert not (project / ".metodoloji").exists()


def test_check_plugin_has_no_legacy_init_marker_remedy_wording():
    text = CHECK_PLUGIN.read_text(encoding="utf-8")
    assert not any(phrase in text for phrase in LEGACY)
