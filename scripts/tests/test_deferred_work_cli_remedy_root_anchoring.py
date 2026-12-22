"""E-450: deferred-work CLI remedies name runnable rooted commands.

The bench `scripts/bench/bench_deferred_work_cli_remedy_root_anchoring.py` is
the measured contract; these tests pin the same rule on the live CLI.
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
SCRIPT = PLUGIN / "skills" / "code-review" / "scripts" / "deferred-work.py"
SKELETON = PLUGIN / "hooks" / "scripts" / "skeleton.py"
LEDGER_REL = "docs/development/native/deferred-work.md"

CANONICAL = """# Deferred Work

### DW-1: a finding
origin: code review of S-001, 2026-11-03
location: src/a.py:10
severity: high
reason: needs a follow-up
status: open
"""

LEGACY = """# Deferred work

## Deferred from: code review of S-001 (2026-11-03)

- 16-subscription cap unmeasured; a 17th watch evicts the oldest (`hooks/engine/modules/blackboard.py:109`). Pre-existing cap.
"""


def _ledger(project: pathlib.Path, text: str) -> pathlib.Path:
    path = project / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _cli(args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=env)


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(
        r"`(python3 \S+(?:deferred-work|skeleton)\.py [^`\n]+?)`", text)]


def _run(command: str, cwd: pathlib.Path, *subs: tuple[str, str]) -> subprocess.CompletedProcess:
    concrete = command
    for old, new in subs:
        concrete = concrete.replace(old, new)
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return subprocess.run(shlex.split(concrete), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=env)


def _assert_dw(command: str, root: pathlib.Path, *needles: str) -> None:
    assert command.startswith("python3 " + str(SCRIPT) + " "), command
    assert command.endswith(f"--project-root {root}"), command
    for needle in needles:
        assert needle in command, (needle, command)


def test_check_and_migrate_remedies_are_anchored_rooted_and_runnable(tmp_path):
    project = tmp_path / "project"
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    path = _ledger(project, LEGACY)

    check = _cli(["--check", "--project-root", str(project)], cwd)
    assert check.returncode == 0 and "un-migrated" in check.stdout
    migrate_cmd = _commands(check.stdout)
    assert len(migrate_cmd) == 1, check.stdout
    _assert_dw(migrate_cmd[0], project.resolve(), "--migrate", "--write")

    machine = _cli(["--check", "--json", "--project-root", str(project)], cwd)
    payload = json.loads(machine.stdout)
    assert len(payload["warnings"]) == 1
    json_cmds = _commands(payload["warnings"][0])
    assert len(json_cmds) == 1
    _assert_dw(json_cmds[0], project.resolve(), "--migrate", "--write")

    before = path.read_text(encoding="utf-8")
    dry = _cli(["--migrate", "--project-root", str(project)], cwd)
    dry_cmds = _commands(dry.stdout)
    assert len(dry_cmds) == 1, dry.stdout
    _assert_dw(dry_cmds[0], project.resolve(), "--migrate", "--write")
    assert path.read_text(encoding="utf-8") == before

    assert _run(dry_cmds[0], cwd).returncode == 0
    text = path.read_text(encoding="utf-8")
    assert "### DW-1:" in text and "## Deferred from:" not in text
    assert not list(cwd.iterdir())


def test_no_ledger_remedy_installs_skeleton_from_another_cwd(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    for name, args in (("add", ["--add", "--title", "t", "--origin", "o"]),
                       ("close", ["--close", "--id", "1", "--resolution", "r"])):
        project = tmp_path / name
        res = _cli([*args, "--project-root", str(project)], cwd)
        assert res.returncode == 1 and "no ledger" in res.stdout
        commands = _commands(res.stdout)
        assert len(commands) == 1, res.stdout
        command = commands[0]
        assert command.startswith("python3 " + str(SKELETON) + " --install ")
        assert command.endswith(f"--project-root {project.resolve()}")
        assert _run(command, cwd).returncode == 0
        assert (project / LEDGER_REL).is_file()
        assert _cli([*args, "--project-root", str(project)], cwd).returncode == 0
    assert not list(cwd.iterdir())


def test_close_and_add_refusals_name_rooted_commands_and_drop_bare_flags(tmp_path):
    project = tmp_path / "project"
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    _ledger(project, CANONICAL)

    missing_id = _cli(["--close", "--project-root", str(project)], cwd)
    cmd_id = _commands(missing_id.stderr)
    assert missing_id.returncode == 1 and len(cmd_id) == 1
    _assert_dw(cmd_id[0], project.resolve(), "--close", "--resolution", "DW-<n>")

    missing_res = _cli(["--close", "--id", "1", "--project-root", str(project)], cwd)
    text = missing_res.stdout + missing_res.stderr
    cmd_res = _commands(text)
    assert len(cmd_res) == 1, text
    _assert_dw(cmd_res[0], project.resolve(), "--close", "--id", "DW-1",
               "--resolution", '"<outcome>"')
    assert _run(cmd_res[0], cwd, ('"<outcome>"', '"shipped fix"')).returncode == 0
    assert "resolution: shipped fix" in (project / LEDGER_REL).read_text(encoding="utf-8")

    _ledger(project, CANONICAL)
    keep = _cli(["--close", "--id", "1", "--resolution", "keep",
                 "--decision", "keep-open", "--project-root", str(project)], cwd)
    keep_text = keep.stdout + keep.stderr
    assert keep.returncode == 1 and "keep-open contradicts" in keep_text
    keep_cmds = _commands(keep_text)
    assert len(keep_cmds) == 1
    _assert_dw(keep_cmds[0], project.resolve(), "--close", "--id", "DW-1")

    _ledger(project, CANONICAL)
    add_missing = _cli(["--add", "--project-root", str(project)], cwd)
    cmd_add = _commands(add_missing.stderr)
    assert add_missing.returncode == 1 and len(cmd_add) == 1
    _assert_dw(cmd_add[0], project.resolve(), "--add", "--title", '"<title>"',
               "--origin", '"<origin>"')

    for phrase in ("`--migrate --write`", "`--check`", "`--add`", "`--close`",
                   "`run init`", "pass --write to apply"):
        for output in (missing_id.stderr, missing_res.stdout + missing_res.stderr,
                       keep_text, add_missing.stderr):
            assert phrase not in output, (phrase, output)

    clean = _cli(["--check", "--project-root", str(project)], cwd)
    assert clean.returncode == 0 and not _commands(clean.stdout)
    assert not list(cwd.iterdir())
