"""E-464: init's audit next step is a runnable rooted shell command.

The bench `scripts/bench/bench_init_audit_next_step_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live CLI/tool/doc
surfaces.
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
CHECK_PLUGIN = PLUGIN / "scripts" / "check-plugin.sh"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import hermes_tools  # noqa: E402

LEGACY = ("/metodoloji:audit", "/metodoloji-audit")
DRIFT = "record skeleton installed but .metodoloji/initialized is missing"
CONSISTENT = "init marker consistent with skeleton (marker present)"


def _env(extra: dict | None = None) -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    env.update(extra or {})
    return env


def _run(argv: list[str], cwd: pathlib.Path,
         extra_env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=180,
                          stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env(extra_env))


def _anchored(command: str, root: pathlib.Path) -> bool:
    return (command.startswith(
                f"sh {shlex.quote(str(CHECK_PLUGIN))} --project-root ")
            and command.endswith(shlex.quote(str(root.resolve())))
            and not any(phrase in command for phrase in LEGACY))


def test_skeleton_install_json_next_step_is_anchored_and_audits_root(tmp_path):
    project = tmp_path / "my workspace" / "project"
    project.mkdir(parents=True)
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    proc = _run([sys.executable, str(SKELETON), "--install", "--json",
                 "--project-root", "my workspace/project"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    step = payload["next_step"]
    assert _anchored(step, project)
    assert "--project-root my workspace/project" not in step
    assert not any(phrase in step for phrase in LEGACY)

    # Executing the printed handoff from another cwd audits the target root.
    healthy = tmp_path / "healthy"
    healthy.mkdir()
    assert _run([sys.executable, str(SKELETON), "--install",
                 "--project-root", str(healthy)], cwd).returncode == 0
    (project / ".metodoloji" / "initialized").unlink()
    audit = _run(shlex.split(step), cwd,
                 {"OPENHANDS_PROJECT_DIR": str(healthy)})
    assert audit.returncode == 1
    assert DRIFT in audit.stdout and CONSISTENT not in audit.stdout
    assert not list(cwd.iterdir())


def test_check_plugin_requires_project_root_value_and_honors_flag(tmp_path):
    missing = _run(["sh", str(CHECK_PLUGIN), "--project-root"], tmp_path)
    empty = _run(["sh", str(CHECK_PLUGIN), "--project-root="], tmp_path)
    assert missing.returncode == 2 and "requires a directory" in missing.stderr
    assert empty.returncode == 2 and "requires a directory" in empty.stderr

    healthy = tmp_path / "healthy"
    drift = tmp_path / "drift"
    healthy.mkdir()
    drift.mkdir()
    _run([sys.executable, str(SKELETON), "--install",
          "--project-root", str(healthy)], tmp_path)
    _run([sys.executable, str(SKELETON), "--install",
          "--project-root", str(drift)], tmp_path)
    (drift / ".metodoloji" / "initialized").unlink()
    audit = _run(["sh", str(CHECK_PLUGIN), "--project-root", str(healthy)],
                 tmp_path, {"OPENHANDS_PROJECT_DIR": str(drift)})
    assert CONSISTENT in audit.stdout and DRIFT not in audit.stdout


def test_hermes_init_next_step_is_the_anchored_audit_command(tmp_path):
    project = tmp_path / "it's my workspace" / "project"
    project.mkdir(parents=True)
    payload = json.loads(hermes_tools.handle_init(
        {"project_root": str(project)}))
    step = payload["next_step"]
    assert payload["success"] is True
    assert _anchored(step, project)
    assert payload["install"]["next_step"] == step
    assert not any(phrase in step for phrase in LEGACY)


def test_init_runbook_names_anchored_audit_not_slash_command():
    text = (PLUGIN / "commands" / "init.md").read_text(encoding="utf-8")
    assert "/metodoloji:audit" not in text
    assert ("sh {metodoloji-root}/scripts/check-plugin.sh "
            "--project-root {project-root}") in text
