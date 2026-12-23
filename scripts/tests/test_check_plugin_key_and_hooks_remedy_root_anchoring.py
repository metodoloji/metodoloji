"""E-468: check-plugin key and hooks.json remedies name runnable anchored commands.

The bench `scripts/bench/bench_check_plugin_key_and_hooks_remedy_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
CHECK_PLUGIN = PLUGIN / "scripts" / "check-plugin.sh"
SYNC = PLUGIN / "scripts" / "sync-hooks-json.py"
GATE = PLUGIN / "skills" / "research-experiment" / "scripts" / "run_experiment.py"


def _env(home: pathlib.Path) -> dict:
    env = {**os.environ,
           "HOME": str(home),
           "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "METODOLOJI_GATE_KEY", "METODOLOJI_NO_BLACKBOARD"):
        env.pop(key, None)
    return env


def test_init_secret_command_is_anchored_and_creates_key_from_elsewhere(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    printed = subprocess.run(
        [sys.executable, str(GATE), "--print-init-secret-command"],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env(home))
    command = printed.stdout.strip()
    assert printed.returncode == 0
    assert command == ("python3 " + shlex.quote(str(GATE)) + " --init-secret")

    strict = subprocess.run(
        ["sh", str(CHECK_PLUGIN), "--strict-keys",
         "--project-root", str(PLUGIN)],
        capture_output=True, text=True, timeout=300,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env(home))
    assert strict.returncode == 1
    assert f"[ERROR] gate key MISSING. Run: {command}" in strict.stdout
    assert "python3 $GATE --init-secret" not in strict.stdout
    assert not list(cwd.iterdir())

    created = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env(home))
    assert created.returncode == 0, created.stderr
    assert (home / ".metodoloji" / "gate-key").is_file()
    assert not list(cwd.iterdir())


def test_check_plugin_hooks_drift_remedy_is_anchored_and_repairs(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    hooks = PLUGIN / "hooks" / "hooks.json"
    backup = hooks.read_bytes()
    drifted = backup.replace(b'\\"/workspace\\"', b'\\"/bogus\\"', 1)
    assert drifted != backup
    try:
        hooks.write_bytes(drifted)
        audit = subprocess.run(
            ["sh", str(CHECK_PLUGIN), "--project-root", str(PLUGIN)],
            capture_output=True, text=True, timeout=300,
            stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env(home))
    finally:
        hooks.write_bytes(backup)
    assert audit.returncode == 1
    line = next(ln for ln in audit.stdout.splitlines()
                if "hooks.json locator drifted" in ln)
    assert "python3 scripts/sync-hooks-json.py --write" not in audit.stdout
    command = line.split("— run: ", 1)[1].strip()
    assert command == ("python3 " + shlex.quote(str(SYNC)) + " --write "
                       + shlex.quote(str(hooks.resolve())))
    assert not list(cwd.iterdir())


def _manifest(module, manifest: pathlib.Path) -> None:
    cmds = {"bootstrap": module.hook_command("bootstrap"),
            "pre": module.hook_command("pre").replace('"/workspace"',
                                                      '"/bogus"', 1),
            "audit": module.hook_command("audit"),
            "stop": module.hook_command("stop")}
    data = {"hooks": {
        "SessionStart": [{"hooks": [{"type": "command",
                                     "command": cmds["bootstrap"]}]}],
        "PreToolUse": [{"matcher": "Write|Edit|PowerShell|NotebookEdit",
                        "hooks": [{"type": "command",
                                   "command": cmds["pre"]}]}],
        "PostToolUse": [{"matcher": "Write|Edit|PowerShell|NotebookEdit",
                         "hooks": [{"type": "command",
                                    "command": cmds["pre"], "async": True}]}],
        "Stop": [{"hooks": [
            {"type": "command", "command": cmds["stop"]},
            {"type": "command", "command": cmds["audit"]},
        ]}],
    }}
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def test_print_remedy_quotes_spaced_manifest_and_repairs_it(tmp_path):
    spec = importlib.util.spec_from_file_location("sync_e468_test", SYNC)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    folder = tmp_path / "it's my project"
    manifest = folder / "hooks.json"
    _manifest(module, manifest)
    cwd = tmp_path / "other place"
    cwd.mkdir()
    printed = subprocess.run(
        [sys.executable, str(SYNC), "--print-remedy", str(manifest)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env(tmp_path))
    command = printed.stdout.strip()
    assert printed.returncode == 0
    assert command == ("python3 " + shlex.quote(str(SYNC)) + " --write "
                       + shlex.quote(str(manifest.resolve())))
    assert "it'\"'\"'s my project" in command
    repaired = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env(tmp_path))
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    check = subprocess.run(
        [sys.executable, str(SYNC), "--check", str(manifest)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env(tmp_path))
    assert check.returncode == 0 and "[OK]" in check.stdout
    assert not list(cwd.iterdir())
