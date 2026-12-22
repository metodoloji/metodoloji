"""E-452: sync-story-qr names runnable rooted apply/check remedies.

The bench `scripts/bench/bench_sync_story_qr_remedy_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = PLUGIN / "scripts" / "sync-story-qr.py"


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _pending_project(root: pathlib.Path) -> pathlib.Path:
    stories = root / "docs" / "development" / "stories"
    quality = root / "docs" / "quality"
    stories.mkdir(parents=True, exist_ok=True)
    quality.mkdir(parents=True, exist_ok=True)
    (stories / "S-021.md").write_text(
        "# Methodology Record: S-021\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n\n"
        "## Quality Record (QR)\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | \u23f3 pending | \u2014 | \u2014 |\n"
        "### QR Summary\n- **QR Record Path**: docs/quality/QR-018.md\n",
        encoding="utf-8")
    (quality / "QR-018.md").write_text(
        "# Quality Record: QR-018\n\n- **Status:** APPROVED\n- **Story:** S-021\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | \u2705 passed | bench | 2026-12-03 |\n",
        encoding="utf-8")
    return root


def _cli(args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 \S+sync-story-qr\.py [^`\n]+?)`", text)]


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())


def test_pending_table_check_and_dry_run_name_runnable_rooted_apply(tmp_path):
    project = _pending_project(tmp_path / "project")
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    story = project / "docs" / "development" / "stories" / "S-021.md"
    before = story.read_text(encoding="utf-8")

    check = _cli(["--check", "--project-root", str(project)], cwd)
    assert check.returncode == 1 and "needing sync: 1" in check.stdout
    commands = _commands(check.stdout)
    assert len(commands) == 1, check.stdout
    _assert_rooted(commands[0], project.resolve(), "--apply")

    dry = _cli(["--dry-run", "--project-root", str(project)], cwd)
    assert dry.returncode == 0
    dry_commands = _commands(dry.stdout)
    assert len(dry_commands) == 1 and dry_commands[0] == commands[0]
    assert story.read_text(encoding="utf-8") == before

    apply = _run(commands[0], cwd)
    assert apply.returncode == 0 and "rewrote 1 file(s)" in apply.stdout
    assert "DoD-001 | \u2705 passed" in story.read_text(encoding="utf-8")
    follow = _commands(apply.stdout)
    assert len(follow) == 1
    _assert_rooted(follow[0], project.resolve(), "--check")
    verified = _run(follow[0], cwd)
    assert verified.returncode == 0 and "needing sync: 0" in verified.stdout
    assert not _commands(verified.stdout)
    assert not list(cwd.iterdir())


def test_non_fixable_findings_stay_command_free(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (stories / "S-090.md").write_text(
        "# Methodology Record: S-090\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n\n"
        "## Quality Record (QR)\n\n"
        "- **QR Record Path**: docs/quality/QR-090.md\n", encoding="utf-8")
    dangling = _cli(["--check", "--project-root", str(tmp_path)], cwd)
    assert dangling.returncode == 1 and "DANGLING" in dangling.stdout
    assert not _commands(dangling.stdout)

    unowned = tmp_path / "unowned"
    (unowned / "docs" / "development" / "stories").mkdir(parents=True)
    (unowned / "docs" / "development" / "stories" / "S-091.md").write_text(
        "# Story: S-091\n- **Status:** done\n", encoding="utf-8")
    res = _cli(["--check", "--project-root", str(unowned)], cwd)
    assert res.returncode == 1 and "UNOWNED" in res.stdout
    assert not _commands(res.stdout)


def test_clean_runs_are_quiet_and_no_bare_option_spelling_remains(tmp_path):
    project = _pending_project(tmp_path / "project")
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    first = _cli(["--check", "--project-root", str(project)], cwd)
    second = _cli(["--check", "--project-root", str(project)], cwd)
    assert first.stdout == second.stdout and first.stderr == second.stderr
    text = first.stdout + first.stderr
    for phrase in ("`--apply`", "`--check`"):
        assert phrase not in text, (phrase, text)

    assert _cli(["--apply", "--project-root", str(project)], cwd).returncode == 0
    clean = _cli(["--check", "--project-root", str(project)], cwd)
    assert clean.returncode == 0 and not _commands(clean.stdout)
    dry = _cli(["--dry-run", "--project-root", str(project)], cwd)
    assert dry.returncode == 0 and not _commands(dry.stdout)
    assert not list(cwd.iterdir())


def _assert_rooted(command: str, root: pathlib.Path, *needles: str) -> None:
    assert command.startswith("python3 " + str(SCRIPT) + " "), command
    assert command.endswith(f"--project-root {root}"), command
    for needle in needles:
        assert needle in command, (needle, command)
