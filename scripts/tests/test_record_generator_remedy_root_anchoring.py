"""E-451: the S/QR record generators' refusal remedies run from another cwd.

The bench `scripts/bench/bench_record_generator_remedy_root_anchoring.py` is
the measured contract; these tests pin the same rule on the live CLIs.
"""

from __future__ import annotations

import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
QR_SCRIPT = PLUGIN / "scripts" / "create-qr-record.py"
S_SCRIPT = PLUGIN / "scripts" / "create-methodology-record.py"
STORY_FIXTURE = PLUGIN / "scripts" / "tests" / "fixtures" / "example-1-1-bench-in-ci.md"


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path):
    return subprocess.run([sys.executable, str(script), *args],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run(command: str, cwd: pathlib.Path):
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(
        r"`(python3 [^`\n]+?(?:create-qr-record|create-methodology-record)\.py [^`\n]+?)`",
        text)]


def _story(root: pathlib.Path) -> pathlib.Path:
    path = root / "story.md"
    path.write_text(STORY_FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def test_existing_record_refusals_name_runnable_rooted_force_commands(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    for script, rel in (
        (QR_SCRIPT, "docs/quality/QR-001.md"),
        (S_SCRIPT, "docs/development/stories/S-001.md"),
    ):
        project = tmp_path / script.stem
        project.mkdir()
        story = _story(project)
        target = project / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("sentinel\n", encoding="utf-8")
        res = _cli(script, ["--story", str(story), "--sira", "1",
                            "--project-root", str(project)], cwd)
        assert res.returncode == 2 and "already exists" in res.stderr
        assert target.read_text(encoding="utf-8") == "sentinel\n"
        commands = _commands(res.stderr)
        assert len(commands) == 1, res.stderr
        command = commands[0]
        assert command.startswith("python3 " + str(script) + " ")
        assert command.endswith(f"--project-root {project.resolve()}")
        assert f"--story {story.resolve()}" in command and "--sira 1" in command
        assert "--force" in command
        run = _run(command, cwd)
        assert run.returncode == 0, run.stderr
        assert "sentinel" not in target.read_text(encoding="utf-8")
    assert not list(cwd.iterdir())


def test_claimed_id_refusals_name_runnable_next_free_sira_commands(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    cases = (
        (QR_SCRIPT, "docs/development/QR-001.md", "docs/quality/QR-002.md"),
        (S_SCRIPT, "docs/development/stories/S-001-gate.md",
         "docs/development/stories/S-002.md"),
    )
    for script, legacy_rel, new_rel in cases:
        project = tmp_path / script.stem
        project.mkdir()
        story = _story(project)
        legacy = project / legacy_rel
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text("claimed legacy\n", encoding="utf-8")
        res = _cli(script, ["--story", str(story), "--sira", "1",
                            "--project-root", str(project)], cwd)
        assert res.returncode == 2 and "Duplicate record ID" in res.stderr
        assert legacy.read_text(encoding="utf-8") == "claimed legacy\n"
        commands = _commands(res.stderr)
        assert len(commands) == 1, res.stderr
        command = commands[0]
        assert command.startswith("python3 " + str(script) + " ")
        assert command.endswith(f"--project-root {project.resolve()}")
        assert f"--story {story.resolve()}" in command
        assert "--sira 2" in command and "--force" not in command
        run = _run(command, cwd)
        assert run.returncode == 0, run.stderr
        assert (project / new_rel).is_file()
        assert legacy.read_text(encoding="utf-8") == "claimed legacy\n"
    assert not list(cwd.iterdir())


def test_no_legacy_bare_wording_and_benign_outputs_stay_command_free(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    for script in (QR_SCRIPT, S_SCRIPT):
        project = tmp_path / script.stem
        project.mkdir()
        story = _story(project)
        rel = ("docs/quality/QR-001.md" if script == QR_SCRIPT
               else "docs/development/stories/S-001.md")
        target = project / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("sentinel\n", encoding="utf-8")
        refused = _cli(script, ["--story", str(story), "--sira", "1",
                                "--project-root", str(project)], cwd)
        text = refused.stdout + refused.stderr
        for phrase in ("use --force to replace this exact file",
                       "Pick a free --sira.", "`--force`", "`--sira "):
            assert phrase not in text, (phrase, text)

        missing = project / "nope.md"
        assert _cli(script, ["--story", str(missing),
                             "--project-root", str(project)], cwd).returncode == 1
        fresh_project = tmp_path / (script.stem + "-fresh")
        fresh_project.mkdir()
        fresh_story = _story(fresh_project)
        fresh = _cli(script, ["--story", str(fresh_story),
                              "--project-root", str(fresh_project)], cwd)
        assert fresh.returncode == 0 and "record created" in fresh.stdout.lower()
        assert not _commands(fresh.stdout + fresh.stderr)
    assert not list(cwd.iterdir())
