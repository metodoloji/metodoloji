"""E-465: release-tags' next-push footer names a runnable rooted git command.

The bench `scripts/bench/bench_release_tags_push_commit_remedy_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = PLUGIN / "scripts" / "release-tags.py"

_ENV = {**os.environ,
        "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
        "METODOLOJI_BLACKBOARD_BACKEND": "json"}
for _key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
    _ENV.pop(_key, None)

LEGACY = "next: push the commit that carries the current version, then"


def _git(root: pathlib.Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True,
                          text=True, encoding="utf-8", env=_ENV,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout.strip()


def _seed(root: pathlib.Path, commits: int = 3) -> list[str]:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", "main")
    shas = []
    for i in range(commits):
        (root / f"f{i}.txt").write_text(f"{i}\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", f"commit {i}")
        shas.append(_git(root, "rev-parse", "HEAD"))
    return shas


def _bare(path: pathlib.Path) -> pathlib.Path:
    subprocess.run(["git", "init", "-q", "--bare", str(path)], check=True,
                   env=_ENV, capture_output=True, stdin=subprocess.DEVNULL)
    return path


def _cli(args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_ENV)


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_ENV)


def _push_commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(git -C [^`\n]+ push [^`\n]+ HEAD)`", text or "")]


def test_printed_next_push_command_is_rooted_and_pushes_commit(tmp_path):
    repo = tmp_path / "it's my repo"
    shas = _seed(repo, 3)
    _git(repo, "tag", "v0.1.0", shas[0])
    remote = _bare(tmp_path / "remote.git")
    _git(repo, "remote", "add", "origin", str(remote))
    cwd = tmp_path / "other place"
    cwd.mkdir()

    applied = _cli(["--root", str(repo), "--apply"], cwd)
    assert applied.returncode == 0, applied.stderr
    assert LEGACY not in applied.stdout
    commands = _push_commands(applied.stdout)
    assert len(commands) == 1, applied.stdout
    command = commands[0]
    assert command.startswith(
        "git -C " + shlex.quote(str(repo.resolve())) + " push ")
    assert command.endswith(" origin HEAD")
    pushed = _run(command, cwd)
    assert pushed.returncode == 0, pushed.stderr
    assert _git(remote, "rev-parse", "--verify", "refs/heads/main") == shas[-1]
    proc = subprocess.run(["git", "for-each-ref", "--format=%(refname)",
                           "refs/tags"], cwd=remote, capture_output=True,
                          text=True, env=_ENV, stdin=subprocess.DEVNULL)
    assert proc.stdout.strip() == ""  # the commit push must not publish tags
    assert not list(cwd.iterdir())


def test_non_default_remote_and_relative_root_are_anchored(tmp_path):
    repo = tmp_path / "rel repo"
    shas = _seed(repo, 2)
    _git(repo, "tag", "v0.1.0", shas[0])
    remote = _bare(tmp_path / "upstream.git")
    _git(repo, "remote", "add", "upstream", str(remote))
    caller = tmp_path / "caller"
    caller.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    rel = os.path.relpath(repo, caller)

    applied = _cli(["--root", rel, "--apply", "--remote", "upstream"], caller)
    assert applied.returncode == 0, applied.stderr
    commands = _push_commands(applied.stdout)
    assert len(commands) == 1, applied.stdout
    command = commands[0]
    assert str(repo.resolve()) in command and "rel repo" in command
    assert command.endswith(" upstream HEAD")
    pushed = _run(command, elsewhere)
    assert pushed.returncode == 0, pushed.stderr
    assert _git(remote, "rev-parse", "--verify", "refs/heads/main") == shas[-1]
    assert not list(caller.iterdir()) and not list(elsewhere.iterdir())


def test_refusals_stay_command_free_and_plan_names_only_apply_remedy(tmp_path):
    repo = tmp_path / "repo"
    shas = _seed(repo, 2)
    _git(repo, "tag", "v0.1.0", shas[0])
    _git(repo, "tag", "v0.1.9", shas[1])
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()

    refused = _cli(["--root", str(repo), "--apply"], cwd)
    assert refused.returncode == 1 and "cannot place" in refused.stderr
    assert not _push_commands(refused.stdout + refused.stderr)
    assert "next:" not in refused.stdout + refused.stderr

    plan = _cli(["--root", str(repo), "--plan"], cwd)
    assert plan.returncode == 0 and "plan only" in plan.stdout
    assert not _push_commands(plan.stdout + plan.stderr)
    assert ("python3 " + str(SCRIPT) + " --apply ") in plan.stdout
    assert not list(cwd.iterdir())
