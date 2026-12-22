"""E-446: skeleton drift and incomplete-skeleton remedies name rooted commands.

The bench `scripts/bench/bench_skeleton_drift_repair_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import json
import os
import pathlib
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


def _env(extra: dict | None = None) -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    env.update(extra or {})
    return env


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env())


def _install(project: pathlib.Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(SKELETON), "--install",
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, env=_env())
    assert proc.returncode == 0, proc.stdout + proc.stderr


def _status(project: pathlib.Path, cwd: pathlib.Path,
            as_json: bool = False) -> subprocess.CompletedProcess:
    args = ["--status", "--project-root", str(project)]
    if as_json:
        args.append("--json")
    return subprocess.run(
        [sys.executable, str(SKELETON), *args], capture_output=True, text=True,
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _drift_step(project: pathlib.Path) -> tuple[str, str]:
    steps = [s for s in orient.build(project)["next_steps"]
             if "skeleton/marker drift:" in s]
    assert len(steps) == 1, steps
    step = steps[0]
    assert " — repair: " in step, step
    return step, step.split(" — repair: ", 1)[1].strip()


def test_orient_drift_steps_are_rooted_and_repair_from_elsewhere(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()

    broken = tmp_path / "broken"
    (broken / "docs/experiments").mkdir(parents=True)
    (broken / "docs/experiments/_template.md").write_text("x", encoding="utf-8")
    step, command = _drift_step(broken)
    assert "skeleton installed but .metodoloji/initialized is missing" in step
    assert command.startswith("python3 " + str(SKELETON) + " ")
    assert command.endswith(f"--project-root {broken}")
    assert _run(command, cwd).returncode == 0
    assert (broken / ".metodoloji/initialized").is_file()
    assert not list(cwd.iterdir())

    stale = tmp_path / "stale"
    marker = stale / ".metodoloji/initialized"
    marker.parent.mkdir(parents=True)
    marker.write_text("initialized_at: 2026-01-01T00:00:00Z\n", encoding="utf-8")
    step2, command2 = _drift_step(stale)
    assert "marker present but no skeleton copy found" in step2
    assert command2.endswith(f"--project-root {stale}")
    assert _run(command2, cwd).returncode == 0
    assert (stale / "docs/experiments/_template.md").is_file()
    assert marker.read_text(encoding="utf-8") == "initialized_at: 2026-01-01T00:00:00Z\n"
    assert not list(cwd.iterdir())

    incomplete = tmp_path / "incomplete"
    _install(incomplete)
    missing = incomplete / "docs/research/external/README.md"
    missing.unlink()
    edited = incomplete / "docs/development/README.md"
    edited.write_text("local edit\n", encoding="utf-8")
    step3, command3 = _drift_step(incomplete)
    assert "record skeleton is incomplete" in step3
    assert "skeleton.py --install" not in step3.split(" — repair: ", 1)[0]
    assert command3.endswith(f"--project-root {incomplete}")
    assert _run(command3, cwd).returncode == 0
    assert missing.is_file()
    assert edited.read_text(encoding="utf-8") == "local edit\n"
    assert not list(cwd.iterdir())


def test_skeleton_cli_status_remedies_are_rooted_and_quiet_when_healthy(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()

    incomplete = tmp_path / "incomplete"
    _install(incomplete)
    missing = incomplete / "docs/research/external/README.md"
    missing.unlink()
    edited = incomplete / "docs/development/README.md"
    edited.write_text("local edit\n", encoding="utf-8")
    status = _status(incomplete, cwd)
    assert status.returncode == 1
    line = next(ln for ln in status.stdout.splitlines() if "repair:" in ln)
    command = line.split("repair:", 1)[1].strip()
    assert command.startswith("python3 " + str(SKELETON) + " ")
    assert command.endswith(f"--project-root {incomplete}")
    assert _run(command, cwd).returncode == 0
    assert missing.is_file()
    assert edited.read_text(encoding="utf-8") == "local edit\n"
    assert not list(cwd.iterdir())

    unreadable = tmp_path / "unreadable"
    _install(unreadable)
    marker = unreadable / ".metodoloji/initialized"
    marker.write_bytes(b"\xff\xfe\x00 binary")
    status2 = _status(unreadable, cwd)
    assert status2.returncode == 1 and "unreadable" in status2.stdout
    assert "re-run skeleton.py --install" not in status2.stdout
    line2 = next(ln for ln in status2.stdout.splitlines() if "install once:" in ln)
    command2 = line2.split("install once:", 1)[1].strip()
    assert command2.endswith(f"--project-root {unreadable}")
    assert _run(command2, cwd).returncode == 0
    assert _run(command2, cwd).returncode == 0
    assert marker.read_text(encoding="utf-8").strip()

    healthy = tmp_path / "healthy"
    _install(healthy)
    before = sorted((str(p.relative_to(healthy)), p.read_bytes())
                    for p in healthy.rglob("*") if p.is_file())
    status3 = _status(healthy, cwd)
    assert status3.returncode == 0
    assert "install once:" not in status3.stdout and "repair:" not in status3.stdout
    assert "skeleton.py --install" not in status3.stdout
    after = sorted((str(p.relative_to(healthy)), p.read_bytes())
                   for p in healthy.rglob("*") if p.is_file())
    assert before == after

    json_status = _status(incomplete, cwd, as_json=True)
    payload = json.loads(json_status.stdout)
    assert json_status.returncode == 0  # repaired above
    assert payload["problems"] == []
    assert "repair:" not in json_status.stdout
    assert "install once" not in json_status.stdout


def test_orient_fresh_install_and_bootstrap_hints_stay_rooted(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    steps = [s for s in orient.build(project)["next_steps"]
             if "skeleton.py" in s]
    assert len(steps) == 1
    command = steps[0].split("run: ", 1)[1]
    assert command.startswith("python3 " + str(SKELETON) + " ")
    assert command.endswith(f"--project-root {project}")
    assert _run(command, cwd).returncode == 0
    assert (project / "docs/experiments/_template.md").is_file()
    assert not list(cwd.iterdir())

    boot_project = tmp_path / "boot_project"
    boot_project.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    boot = subprocess.run(
        ["bash", str(BOOTSTRAP)], capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env({"HOME": str(home), "CLAUDE_PROJECT_DIR": str(boot_project)}))
    lines = [ln for ln in boot.stdout.splitlines() if ln.strip()]
    ctx = json.loads(lines[-1])["additionalContext"]
    import re
    m = re.search(
        r'python3 "([^"]*skeleton\.py)" --install --project-root "([^"]*)"', ctx)
    assert m, ctx
    boot_cmd = f"python3 {m.group(1)} --install --project-root {m.group(2)}"
    assert boot_cmd.endswith(f"--project-root {boot_project}")
    assert _run(boot_cmd, cwd).returncode == 0
    assert (boot_project / "docs/experiments/_template.md").is_file()
    assert not list(cwd.iterdir())
