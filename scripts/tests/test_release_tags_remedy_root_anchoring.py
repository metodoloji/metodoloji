"""E-456: release-tags' printed remedies name runnable rooted commands.

The bench `scripts/bench/bench_release_tags_remedy_root_anchoring.py` is the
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
SCRIPT = PLUGIN / "scripts" / "release-tags.py"

_ENV = {**os.environ,
        "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
        "METODOLOJI_BLACKBOARD_BACKEND": "json"}
for _key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
    _ENV.pop(_key, None)


def _git(root: pathlib.Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True,
                          text=True, encoding="utf-8", env=_ENV,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout.strip()


def _seed(root: pathlib.Path, commits: int = 4) -> list[str]:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", "main")
    shas = []
    for i in range(commits):
        (root / f"f{i}.txt").write_text(f"{i}\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", f"commit {i}")
        shas.append(_git(root, "rev-parse", "HEAD"))
    return shas


def _cli(args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_ENV)


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_ENV)


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*release-tags\.py [^`\n]+?)`", text)]


def _target(root: pathlib.Path, tag: str) -> str:
    proc = subprocess.run(["git", "rev-parse", "-q", "--verify",
                           f"refs/tags/{tag}^{{commit}}"], cwd=root,
                          capture_output=True, text=True, env=_ENV,
                          stdin=subprocess.DEVNULL)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def test_plan_and_apply_remedies_run_rooted_from_elsewhere(tmp_path):
    repo = tmp_path / "my repo"
    shas = _seed(repo, 4)
    _git(repo, "tag", "v0.1.0", shas[0])
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    plan = _cli(["--root", str(repo), "--plan"], cwd)
    assert plan.returncode == 0 and "plan only" in plan.stdout
    commands = _commands(plan.stdout)
    assert len(commands) == 1, plan.stdout
    command = commands[0]
    assert command.startswith("python3 " + str(SCRIPT) + " --apply ")
    assert command.endswith("--root " + shlex.quote(str(repo.resolve())))
    for phrase in ("(use --apply)", "`--apply`"):
        assert phrase not in plan.stdout
    run = _run(command, cwd)
    assert run.returncode == 0, run.stderr
    assert _target(repo, "v0.1.1") == shas[1]
    assert _target(repo, "v0.1.3") == shas[3]
    assert not list(cwd.iterdir())


def test_blocked_move_remedy_repoints_and_push_remedy_publishes(tmp_path):
    repo = tmp_path / "repo"
    shas = _seed(repo, 3)
    _git(repo, "tag", "v0.1.0", shas[0])
    _git(repo, "tag", "-a", "v0.1.1", "-m", "wrong", shas[2])
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    blocked = _cli(["--root", str(repo), "--apply"], cwd)
    assert blocked.returncode == 1 and "move-mismatched" in blocked.stderr
    commands = _commands(blocked.stderr)
    assert len(commands) == 1, blocked.stderr
    command = commands[0]
    assert command.startswith("python3 " + str(SCRIPT) + " ")
    assert command.endswith("--root " + shlex.quote(str(repo.resolve())))
    assert "--apply" in command and "--move-mismatched" in command
    assert _target(repo, "v0.1.1") == shas[2]
    assert _target(repo, "v0.1.2") == ""
    moved = _run(command, cwd)
    assert moved.returncode == 0, moved.stderr
    assert _target(repo, "v0.1.1") == shas[1]
    assert "re-pointed: ['v0.1.1']" in moved.stdout

    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True,
                   env=_ENV, capture_output=True, stdin=subprocess.DEVNULL)
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-q", "origin", "main", "refs/tags/v0.1.0")
    first = _run(" ".join(["python3", str(SCRIPT), "--root", str(repo),
                           "--apply"]), cwd)
    assert first.returncode == 0 and "not pushed" in first.stdout
    push_commands = _commands(first.stdout)
    assert len(push_commands) == 1, first.stdout
    push = push_commands[0]
    assert push.startswith("python3 " + str(SCRIPT) + " ")
    assert "--apply" in push and "--push" in push
    assert push.endswith("--root " + shlex.quote(str(repo.resolve())))
    published = _run(push, cwd)
    assert published.returncode == 0, published.stderr
    assert "pushed:" in published.stdout
    tags = _git(remote, "for-each-ref", "--format=%(refname)", "refs/tags")
    assert "refs/tags/v0.1.1" in tags and "refs/tags/v0.1.2" in tags
    assert not list(cwd.iterdir())


def test_non_default_remote_and_unplaceable_stay_consistent(tmp_path):
    repo = tmp_path / "repo"
    shas = _seed(repo, 3)
    _git(repo, "tag", "v0.1.0", shas[0])
    remote = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True,
                   env=_ENV, capture_output=True, stdin=subprocess.DEVNULL)
    _git(repo, "remote", "add", "upstream", str(remote))
    _git(repo, "push", "-q", "upstream", "main", "refs/tags/v0.1.0")
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    first = _cli(["--root", str(repo), "--apply", "--remote", "upstream"], cwd)
    assert first.returncode == 0
    push = _commands(first.stdout)[0]
    assert "--remote upstream" in push
    assert _run(push, cwd).returncode == 0
    tags = _git(remote, "for-each-ref", "--format=%(refname)", "refs/tags")
    assert "refs/tags/v0.1.1" in tags

    other = tmp_path / "other"
    shas2 = _seed(other, 2)
    _git(other, "tag", "v0.1.0", shas2[0])
    _git(other, "tag", "v0.1.9", shas2[1])
    refused = _cli(["--root", str(other), "--apply"], cwd)
    assert refused.returncode == 1 and "cannot place" in refused.stderr
    assert not _commands(refused.stdout + refused.stderr)
    assert not list(cwd.iterdir())
