"""E-454: sync-hooks-json's drift remedy names a runnable absolute command.

The bench `scripts/bench/bench_sync_hooks_json_remedy_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live CLI.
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
SCRIPT = PLUGIN / "scripts" / "sync-hooks-json.py"

import importlib.util

_spec = importlib.util.spec_from_file_location("sync_hooks_remedy_test", SCRIPT)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _manifest(root: pathlib.Path, *, drift: bool = True) -> pathlib.Path:
    cmds = {
        "bootstrap": _mod.hook_command("bootstrap"),
        "pre": _mod.hook_command("pre"),
        "audit": _mod.hook_command("audit"),
        "stop": _mod.hook_command("stop"),
    }
    if drift:
        cmds["pre"] = cmds["pre"].replace('"/workspace"', '"/bogus"', 1)
    data = {
        "hooks": {
            "SessionStart": [{"hooks": [{"type": "command",
                                         "command": cmds["bootstrap"],
                                         "timeout": 30}]}],
            "PreToolUse": [{"matcher": "Write|Edit|PowerShell|NotebookEdit",
                            "hooks": [{"type": "command", "command": cmds["pre"],
                                       "timeout": 20}]}],
            "PostToolUse": [{"matcher": "Write|Edit|PowerShell|NotebookEdit",
                             "hooks": [{"type": "command", "command": cmds["pre"],
                                        "async": True}]}],
            "Stop": [{"hooks": [
                {"type": "command", "command": cmds["stop"]},
                {"type": "command", "command": cmds["audit"]},
            ]}],
        }
    }
    path = root / "hooks" / "hooks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def _cli(args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*sync-hooks-json\.py [^`\n]+?)`", text)]


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())


def test_drift_remedy_is_anchored_to_manifest_and_repairs_from_elsewhere(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    manifest = _manifest(tmp_path / "project")
    before = manifest.read_bytes()
    check = _cli(["--check", str(manifest)], cwd)
    assert check.returncode == 1 and "drifted" in check.stdout
    assert manifest.read_bytes() == before
    commands = _commands(check.stdout)
    assert len(commands) == 1, check.stdout
    command = commands[0]
    assert command == ("python3 " + str(SCRIPT) + " --write "
                       + str(manifest.resolve()))
    assert "python3 scripts/sync-hooks-json.py --write" not in check.stdout

    repair = _run(command, cwd)
    assert repair.returncode == 0 and "[OK]" in repair.stdout
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert '"/bogus"' not in data["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    after = _cli(["--check", str(manifest)], cwd)
    assert after.returncode == 0 and "[OK]" in after.stdout
    assert not _commands(after.stdout + after.stderr)
    assert not list(cwd.iterdir())


def test_non_drift_problems_print_no_remedy_and_missing_manifest_is_clean(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    manifest = _manifest(tmp_path / "project", drift=False)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["hooks"]["PreToolUse"][0]["matcher"] = "Write"
    manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    res = _cli(["--check", str(manifest)], cwd)
    assert res.returncode == 1 and "does not cover" in res.stdout
    assert not _commands(res.stdout + res.stderr)

    missing = _cli(["--check", str(tmp_path / "nope.json")], cwd)
    assert missing.returncode == 1 and "ERROR: manifest not found" in missing.stdout
    assert "Traceback" not in missing.stderr and not _commands(missing.stdout)
    assert not list(cwd.iterdir())
