"""E-443: skeleton-init hints initialize the diagnosed project from any cwd.

The bench `scripts/bench/bench_skeleton_init_remedy_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live surfaces.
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
SCRIPTS = PLUGIN / "hooks" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import orient  # noqa: E402

SKELETON = PLUGIN / "hooks" / "scripts" / "skeleton.py"
BOOTSTRAP = PLUGIN / "hooks" / "scripts" / "bootstrap.sh"


def _run_bootstrap(project: pathlib.Path, home: pathlib.Path) -> str:
    home.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "HOME": str(home),
           "CLAUDE_PROJECT_DIR": str(project),
           "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("OPENHANDS_PROJECT_DIR", None)
    proc = subprocess.run(["bash", str(BOOTSTRAP)], capture_output=True,
                          text=True, timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(project), env=env)
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert lines, proc.stderr[-500:]
    return json.loads(lines[-1])["additionalContext"]


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=env)


def _installed(project: pathlib.Path) -> bool:
    return ((project / "docs/experiments/_template.md").is_file()
            and (project / ".metodoloji/initialized").is_file())


def _ctx_command(ctx: str) -> str:
    m = re.search(
        r'python3 "([^"]*skeleton\.py)" --install --project-root "([^"]*)"', ctx)
    assert m, ctx
    return f"python3 {m.group(1)} --install --project-root {m.group(2)}"


def test_orient_build_and_cli_hints_are_rooted_and_install_from_elsewhere(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    digest = orient.build(project)
    steps = [s for s in digest["next_steps"] if "skeleton.py" in s]
    assert len(steps) == 1
    command = steps[0].split("run: ", 1)[1]
    assert command.startswith("python3 " + str(SKELETON) + " ")
    assert f"--project-root {project}" in command
    proc = _run(command, cwd)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _installed(project)
    assert not list(cwd.iterdir())

    project2 = tmp_path / "project2"
    project2.mkdir()
    cwd2 = tmp_path / "elsewhere2"
    cwd2.mkdir()
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    cli = subprocess.run(
        [sys.executable, str(SCRIPTS / "orient.py"),
         "--project-root", str(project2)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd2), env=env)
    assert cli.returncode == 0, cli.stderr
    line = next(ln for ln in cli.stdout.splitlines()
                if "skeleton.py" in ln and "--install" in ln)
    m = re.search(r"(python3 .+?skeleton\.py --install.*)$", line)
    assert m, line
    command2 = m.group(1).strip()
    assert command2.startswith("python3 " + str(SKELETON) + " ")
    assert f"--project-root {project2}" in command2
    proc2 = _run(command2, cwd2)
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr
    assert _installed(project2)
    assert not list(cwd2.iterdir())


def test_bootstrap_hints_are_rooted_and_initialize_the_diagnosed_project(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    ctx = _run_bootstrap(project, home)
    assert "Record skeleton not installed" in ctx
    command = _ctx_command(ctx)
    assert command.startswith("python3 " + str(SKELETON) + " ")
    assert f"--project-root {project}" in command
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    proc = _run(command, cwd)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _installed(project)
    assert not list(cwd.iterdir())

    repair = tmp_path / "repair"
    (repair / "docs/development").mkdir(parents=True)
    tpl = repair / "docs/development/_template_IR.md"
    tpl.write_text("keep me\n", encoding="utf-8")
    home2 = tmp_path / "home2"
    ctx2 = _run_bootstrap(repair, home2)
    assert "marker is MISSING" in ctx2 and "broken init" in ctx2
    repair_command = _ctx_command(ctx2)
    assert f"--project-root {repair}" in repair_command
    cwd2 = tmp_path / "elsewhere2"
    cwd2.mkdir()
    first = _run(repair_command, cwd2)
    second = _run(repair_command, cwd2)
    assert first.returncode == 0 and second.returncode == 0
    assert tpl.read_text(encoding="utf-8") == "keep me\n"
    assert (repair / ".metodoloji/initialized").is_file()
    assert not list(cwd2.iterdir())

    home3 = tmp_path / "home3"
    ctx3 = _run_bootstrap(project, home3)
    assert "--install" not in ctx3 and "already installed" in ctx3
    assert not [s for s in orient.build(project)["next_steps"]
                if "skeleton.py" in s]
