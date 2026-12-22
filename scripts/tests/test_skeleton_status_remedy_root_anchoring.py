"""E-444: the skeleton --status install hint targets the diagnosed project.

The bench `scripts/bench/bench_skeleton_status_remedy_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import json
import os
import pathlib
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
SKELETON = PLUGIN / "hooks" / "scripts" / "skeleton.py"


def _run(args: list[str], cwd: pathlib.Path,
         extra_env: dict | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           **(extra_env or {})}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return subprocess.run(
        [sys.executable, str(SKELETON), *args], capture_output=True, text=True,
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=env)


def _hint(stdout: str) -> str:
    line = next((ln for ln in stdout.splitlines() if "install once:" in ln), "")
    return line.split("install once:", 1)[1].strip() if line else ""


def _run_command(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=env)


def test_status_hint_is_rooted_and_installs_the_diagnosed_project_from_elsewhere(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    status = _run(["--status", "--project-root", str(project)], cwd)
    assert status.returncode == 0
    command = _hint(status.stdout)
    assert command.startswith("python3 " + str(SKELETON) + " --install ")
    assert f"--project-root {project}" in command
    run = _run_command(command, cwd)
    assert run.returncode == 0, run.stdout + run.stderr
    assert (project / "docs/experiments/_template.md").is_file()
    assert (project / ".metodoloji/initialized").is_file()
    assert not list(cwd.iterdir())
    after = _run(["--status", "--project-root", str(project)], cwd)
    assert "record skeleton: installed" in after.stdout
    assert "install once:" not in after.stdout


def test_broken_init_hint_repairs_marker_preserving_templates(tmp_path):
    project = tmp_path / "project"
    template = project / "docs/development/_template_IR.md"
    template.parent.mkdir(parents=True)
    template.write_text("keep me\n", encoding="utf-8")
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    status = _run(["--status", "--project-root", str(project)], cwd)
    assert status.returncode == 1 and "[ERROR]" in status.stdout
    command = _hint(status.stdout)
    assert f"--project-root {project}" in command
    first = _run_command(command, cwd)
    second = _run_command(command, cwd)
    assert first.returncode == 0 and second.returncode == 0
    assert template.read_text(encoding="utf-8") == "keep me\n"
    assert (project / ".metodoloji/initialized").is_file()
    assert not list(cwd.iterdir())


def test_explicit_root_wins_and_json_status_stays_machine_readable(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    extra = {"CLAUDE_PROJECT_DIR": str(decoy),
             "OPENHANDS_PROJECT_DIR": str(decoy)}
    status = _run(["--status", "--project-root", str(project)], cwd, extra)
    command = _hint(status.stdout)
    assert f"--project-root {project}" in command
    assert str(decoy) not in command
    run = _run_command(command, cwd)
    assert run.returncode == 0
    assert (project / ".metodoloji/initialized").is_file()
    assert not any(decoy.iterdir())

    project2 = tmp_path / "project2"
    project2.mkdir()
    as_json = _run(["--status", "--json", "--project-root", str(project2)], cwd)
    payload = json.loads(as_json.stdout)
    assert payload["project_root"] == str(project2.resolve())
    assert payload["installed"] is False
    assert "install once" not in as_json.stdout
    assert not (project2 / ".metodoloji/initialized").exists()
