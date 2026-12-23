"""E-469: bootstrap, skeleton status, and orient init/diagnostic hints quote rooted commands.

The bench `scripts/bench/bench_bootstrap_orient_init_remedy_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surfaces.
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
BOOTSTRAP = PLUGIN / "hooks" / "scripts" / "bootstrap.sh"
SKELETON = PLUGIN / "hooks" / "scripts" / "skeleton.py"
ORIENT = PLUGIN / "hooks" / "scripts" / "orient.py"
JEV = PLUGIN / "hooks" / "scripts" / "jev.py"
GATE = PLUGIN / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
BLACKBOARD = PLUGIN / "hooks" / "scripts" / "blackboard.py"

LEGACY = (
    "run /metodoloji:init once",
    "do NOT re-run /metodoloji:init",
    "python $SYNCED/skills/research-experiment/scripts/run_experiment.py --init-secret",
)


def _env(home: pathlib.Path | None = None,
         project: pathlib.Path | None = None) -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "METODOLOJI_GATE_KEY", "TYPESAFE_API_KEY",
                "TYPESAFE_API_KEY_FILE"):
        env.pop(key, None)
    if home is not None:
        env["HOME"] = str(home)
    if project is not None:
        env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _install_cmd(project: pathlib.Path) -> str:
    return ("python3 " + shlex.quote(str(SKELETON))
            + " --install --project-root "
            + shlex.quote(str(project.resolve())))


def _bootstrap(project: pathlib.Path, home: pathlib.Path,
               cwd: pathlib.Path) -> str:
    proc = subprocess.run(
        ["bash", str(BOOTSTRAP)], capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home=home, project=project))
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert lines, proc.stderr[-400:]
    return json.loads(lines[-1])["additionalContext"]


def _run(command: str, cwd: pathlib.Path,
         env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=env or _env())


def test_bootstrap_fresh_and_broken_hints_are_quoted_and_repair_spaced_project(tmp_path):
    project = tmp_path / "it's my project"
    project.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    cwd = tmp_path / "other place"
    cwd.mkdir()
    run_cwd = tmp_path / "run place"
    run_cwd.mkdir()

    ctx = _bootstrap(project, home, cwd)
    assert not any(phrase in ctx for phrase in LEGACY)
    marker = "Record skeleton not installed — run: "
    command = ctx.split(marker, 1)[1].split(" METODOLOJI session started", 1)[0].strip()
    assert command == _install_cmd(project)
    repaired = _run(command, run_cwd)
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert (project / ".metodoloji/initialized").is_file()
    assert (project / "docs/experiments/_template.md").is_file()
    assert not list(cwd.iterdir()) and not list(run_cwd.iterdir())

    broken = tmp_path / "broken it's project"
    template = broken / "docs/development/_template_IR.md"
    template.parent.mkdir(parents=True)
    template.write_text("keep me\n", encoding="utf-8")
    ctx2 = _bootstrap(broken, tmp_path / "home2", cwd)
    assert not any(phrase in ctx2 for phrase in LEGACY)
    marker2 = "marker is MISSING (broken init) — repair once: "
    command2 = ctx2.split(marker2, 1)[1].split(" (idempotent", 1)[0].strip()
    assert command2 == _install_cmd(broken)
    repaired2 = _run(command2, cwd)
    assert repaired2.returncode == 0, repaired2.stdout + repaired2.stderr
    assert (broken / ".metodoloji/initialized").is_file()
    assert template.read_text(encoding="utf-8") == "keep me\n"


def test_bootstrap_marker_hint_is_slash_free_and_key_hint_creates_key_elsewhere(tmp_path):
    project = tmp_path / "marker project"
    marker = project / ".metodoloji/initialized"
    marker.parent.mkdir(parents=True)
    marker.write_text("initialized_at: 2026-01-01T00:00:00Z\n", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    cwd = tmp_path / "other place"
    cwd.mkdir()
    ctx = _bootstrap(project, home, cwd)
    assert "do NOT re-run init" in ctx
    assert "/metodoloji:init" not in ctx
    assert " --install" not in ctx

    key_project = tmp_path / "key it's project"
    key_project.mkdir()
    home_file = tmp_path / "home file"
    home_file.write_text("not a directory\n", encoding="utf-8")
    ctx2 = _bootstrap(key_project, home_file, cwd)
    assert not any(phrase in ctx2 for phrase in LEGACY)
    command = ctx2.split("gate key: MISSING — ", 1)[1].split(
        ". Record skeleton", 1)[0].strip()
    assert command == "python3 " + shlex.quote(str(GATE)) + " --init-secret"
    isolated = tmp_path / "isolated home"
    isolated.mkdir()
    run_cwd = tmp_path / "run key place"
    run_cwd.mkdir()
    created = _run(command, run_cwd, _env(home=isolated))
    assert created.returncode == 0, created.stderr
    assert (isolated / ".metodoloji/gate-key").is_file()
    assert not list(cwd.iterdir()) and not list(run_cwd.iterdir())


def test_skeleton_status_and_orient_hints_quote_spaced_root(tmp_path):
    project = tmp_path / "skeleton it's project"
    project.mkdir()
    cwd = tmp_path / "other place"
    cwd.mkdir()
    run_cwd = tmp_path / "run place"
    run_cwd.mkdir()
    status = subprocess.run(
        [sys.executable, str(SKELETON), "--status",
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    line = next(ln for ln in status.stdout.splitlines() if "install once:" in ln)
    command = line.split("install once:", 1)[1].strip()
    assert command == _install_cmd(project)
    assert f"--project-root {project}" not in status.stdout
    repaired = _run(command, run_cwd)
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert (project / ".metodoloji/initialized").is_file()

    orient_project = tmp_path / "orient it's project"
    orient_project.mkdir()
    cli = subprocess.run(
        [sys.executable, str(ORIENT), "--project-root", str(orient_project)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    assert cli.returncode == 0, cli.stderr
    cli_line = next(ln for ln in cli.stdout.splitlines()
                    if "skeleton" in ln and " — run: " in ln)
    cli_cmd = cli_line.split(" — run: ", 1)[1].strip()
    assert cli_cmd == _install_cmd(orient_project)
    assert f"--project-root {orient_project}" not in cli.stdout
    assert _run(cli_cmd, run_cwd).returncode == 0
    assert (orient_project / ".metodoloji/initialized").is_file()
    assert not list(cwd.iterdir()) and not list(run_cwd.iterdir())


def test_orient_board_handoff_and_jev_commands_quote_spaced_root(tmp_path):
    if str(PLUGIN / "hooks/scripts") not in sys.path:
        sys.path.insert(0, str(PLUGIN / "hooks/scripts"))
    os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
    import orient  # noqa: PLC0415

    project = tmp_path / "board it's project"
    project.mkdir()
    bb = orient._engine()
    bb.write_key(str(project), "status", "complete", type_="state")
    bb.write_key(str(project), "ux.mailjs", "discovery started", type_="state")
    bb.set_hot(str(project), "ux.mailjs")
    bb.post_handoff(str(project), "ux", "prd.mailjs", "PRD final")
    cwd = tmp_path / "other place"
    cwd.mkdir()
    digest = orient.build(project)
    step = next(s for s in digest["next_steps"]
                if "board focus says 'complete'" in s)
    commands = re.findall(r"`([^`]+)`", step)
    assert len(commands) == 1
    expected = ("python3 " + shlex.quote(str(BLACKBOARD))
                + " write --key status --value in-progress --type state"
                + " --project-root " + shlex.quote(str(project.resolve())))
    assert commands[0] == expected
    assert _run(commands[0], cwd).returncode == 0
    assert bb.read_board(str(project))["keys"]["status"]["value"] == "in-progress"

    peek = digest["handoffs"]["waiting"]["ux"]["peek"]
    assert peek == ("python3 " + shlex.quote(str(BLACKBOARD))
                    + " handoffs --skill ux --project-root "
                    + shlex.quote(str(project.resolve())))
    assert _run(peek, cwd).returncode == 0

    jev_project = tmp_path / "jev it's project"
    (jev_project / "docs").mkdir(parents=True)
    (jev_project / "docs/config.toml").write_text(
        '[core]\nproject_name = "p"\n'
        '[jev]\nenabled = true\negress = "redacted"\n'
        'surfaces = ["record-preflight"]\n', encoding="utf-8")
    jev_digest = orient.build(jev_project)
    jev_step = next(s for s in jev_digest["next_steps"]
                    if s.startswith("Jev is enabled"))
    assert jev_step.split(" — run: ", 1)[1].strip() == (
        "python3 " + shlex.quote(str(JEV)) + " status --project-root "
        + shlex.quote(str(jev_project.resolve())))
    assert not list(cwd.iterdir())


def test_sources_carry_no_legacy_bootstrap_or_orient_command_wording():
    boot = BOOTSTRAP.read_text(encoding="utf-8")
    orient = ORIENT.read_text(encoding="utf-8")
    assert not any(phrase in boot for phrase in LEGACY)
    assert "python3 {_PLUGIN_ROOT}/hooks/scripts/blackboard.py" not in orient
    assert "python3 {_PLUGIN_ROOT}/hooks/scripts/jev.py" not in orient
