#!/usr/bin/env python3
"""bench_release_tags_push_commit_remedy_root_anchoring — is release-tags' next-push footer runnable from another cwd?

    python3 scripts/bench/bench_release_tags_push_commit_remedy_root_anchoring.py --samples docs/experiments/E-465/raw/samples.jsonl
    python3 scripts/bench/bench_release_tags_push_commit_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the post-apply footer names one anchored `git -C <resolved root> push <remote> HEAD` command, drops the bare next-push wording, writes nothing to the caller cwd and leaves the tags local
  2. executing that printed command from another cwd pushes the commit carrying the current version to the remote branch without pushing tags
  3. a non-default --remote is preserved in the printed next-push command and its execution pushes the commit to that remote
  4. a repository root with spaces and an apostrophe round-trips through the printed command and runs from another spaced cwd
  5. a relative --root is resolved to an absolute path in the printed command and that command pushes the diagnosed repository from elsewhere
  6. an --apply --push run still prints the anchored next-push command, which then pushes the commit while the tags were already published
  7. refusals (no remote with --push, unplaceable stray tag, missing baseline) stay command-free and never print the next-push footer
  8. repeated applies print the same anchored next-push command, plan-only still names its anchored --apply remedy and no git push command, and no legacy wording remains

`--broken` monkeypatches the module's `_push_commit_next_line` helper to
return the pre-fix bare "next: push the commit..." sentence, restoring the
non-runnable footer.

The metric is `release_tags_push_commit_remedy_root_anchoring_accuracy`.

Deterministic, offline, stdlib only (uses local git repositories).
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "release-tags.py"

THRESHOLD = "release_tags_push_commit_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "the post-apply footer names one anchored git push command, drops the bare next-push wording, writes nothing to the caller cwd and leaves the tags local",
    "executing that printed command from another cwd pushes the commit carrying the current version to the remote branch without pushing tags",
    "a non-default --remote is preserved in the printed next-push command and its execution pushes the commit to that remote",
    "a repository root with spaces and an apostrophe round-trips through the printed command and runs from another spaced cwd",
    "a relative --root is resolved to an absolute path in the printed command and that command pushes the diagnosed repository from elsewhere",
    "an --apply --push run still prints the anchored next-push command, which then pushes the commit while the tags were already published",
    "refusals (no remote with --push, unplaceable stray tag, missing baseline) stay command-free and never print the next-push footer",
    "repeated applies print the same anchored next-push command, plan-only still names its anchored --apply remedy and no git push command, and no legacy wording remains",
)

LEGACY = "next: push the commit that carries the current version, then"

_ENV = {**os.environ,
        "GIT_AUTHOR_NAME": "bench", "GIT_AUTHOR_EMAIL": "bench@example.invalid",
        "GIT_COMMITTER_NAME": "bench",
        "GIT_COMMITTER_EMAIL": "bench@example.invalid",
        "METODOLOJI_BLACKBOARD_BACKEND": "json"}
for _key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
    _ENV.pop(_key, None)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(module, broken: bool) -> None:
    if broken:
        module._push_commit_next_line = (
            lambda root, args: "next: push the commit that carries the current "
            "version, then let CI cut the tag for it (its own commit is one "
            "more number)")


def _git(root: pathlib.Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True,
                          text=True, encoding="utf-8", env=_ENV,
                          stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {proc.stdout}{proc.stderr}")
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
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "--bare", str(path)], check=True,
                   env=_ENV, capture_output=True, stdin=subprocess.DEVNULL)
    return path


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _call(module, argv: list[str], cwd) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old_cwd = os.getcwd()
    os.chdir(str(cwd))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = module.main(argv)
            except SystemExit as exc:
                rc = 0 if exc.code is None else int(exc.code)
    finally:
        os.chdir(old_cwd)
    return rc, out.getvalue(), err.getvalue()


def _git_push_commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(git -C [^`\n]+ push [^`\n]+ HEAD)`", text)]


def _release_commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*release-tags\.py [^`\n]+?)`", text)]


def _anchored(command: str, root: pathlib.Path, remote: str = "origin") -> bool:
    return (bool(command)
            and command.startswith("git -C "
                                   + shlex.quote(str(root.resolve()))
                                   + " push ")
            and command.endswith(" " + shlex.quote(remote) + " HEAD"))


def _run(command: str, cwd) -> dict:
    if not command:
        return {"rc": -1, "out": "", "err": ""}
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_ENV)
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _remote_branch(remote: pathlib.Path, branch: str = "main") -> str:
    return _git(remote, "rev-parse", "--verify", f"refs/heads/{branch}")


def _remote_tags(remote: pathlib.Path) -> str:
    proc = subprocess.run(["git", "for-each-ref", "--format=%(refname)",
                           "refs/tags"], cwd=remote, capture_output=True,
                          text=True, encoding="utf-8", env=_ENV,
                          stdin=subprocess.DEVNULL)
    return proc.stdout.strip()


def _probe_footer_command(root):
    module = _load(f"release_footer_{_BROKEN}")
    repo = root / "repo"
    shas = _seed(repo, 3)
    _git(repo, "tag", "v0.1.0", shas[0])
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--root", str(repo), "--apply"], cwd)
    commands = _git_push_commands(out)
    command = commands[0] if len(commands) == 1 else ""
    ok = (rc == 0 and len(commands) == 1
          and _anchored(command, repo.resolve(), "origin")
          and LEGACY not in out
          and "push origin HEAD" in command
          and "created: ['v0.1.1', 'v0.1.2']" in out
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} commands={commands!r} err={err!r} out_tail={out.splitlines()[-2:]!r}"


def _probe_command_pushes_commit(root):
    module = _load(f"release_push_commit_{_BROKEN}")
    repo = root / "repo"
    shas = _seed(repo, 3)
    _git(repo, "tag", "v0.1.0", shas[0])
    remote = _bare(root / "remote.git")
    _git(repo, "remote", "add", "origin", str(remote))
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--root", str(repo), "--apply"], cwd)
    commands = _git_push_commands(out)
    command = commands[0] if len(commands) == 1 else ""
    proc = _run(command, cwd) if _anchored(command, repo.resolve()) else {"rc": -1, "out": "", "err": ""}
    branch = ""
    try:
        branch = _remote_branch(remote)
    except RuntimeError:
        pass
    ok = (rc == 0 and proc["rc"] == 0 and branch == shas[-1]
          and _remote_tags(remote) == ""
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r} branch={branch[:9]!r} err={err!r}"


def _probe_non_default_remote(root):
    module = _load(f"release_remote_{_BROKEN}")
    repo = root / "repo"
    shas = _seed(repo, 2)
    _git(repo, "tag", "v0.1.0", shas[0])
    remote = _bare(root / "upstream.git")
    _git(repo, "remote", "add", "upstream", str(remote))
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--root", str(repo), "--apply",
                                  "--remote", "upstream"], cwd)
    commands = _git_push_commands(out)
    command = commands[0] if len(commands) == 1 else ""
    proc = _run(command, cwd) if _anchored(command, repo.resolve(), "upstream") else {"rc": -1, "out": "", "err": ""}
    branch = ""
    try:
        branch = _remote_branch(remote)
    except RuntimeError:
        pass
    ok = (rc == 0 and "--remote upstream" in out
          and " push origin HEAD" not in command
          and proc["rc"] == 0 and branch == shas[-1]
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r} branch={branch[:9]!r} err={err!r}"


def _probe_spaced_apostrophe_root(root):
    module = _load(f"release_spaced_{_BROKEN}")
    repo = root / "it's my repo"
    shas = _seed(repo, 2)
    _git(repo, "tag", "v0.1.0", shas[0])
    remote = _bare(root / "remote.git")
    _git(repo, "remote", "add", "origin", str(remote))
    cwd = root / "other place"
    cwd.mkdir()
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--root", str(repo), "--apply"], cwd)
    commands = _git_push_commands(out)
    command = commands[0] if len(commands) == 1 else ""
    proc = _run(command, cwd) if _anchored(command, repo.resolve()) else {"rc": -1, "out": "", "err": ""}
    branch = ""
    try:
        branch = _remote_branch(remote)
    except RuntimeError:
        pass
    ok = (rc == 0 and proc["rc"] == 0 and branch == shas[-1]
          and shlex.quote(str(repo.resolve())) in command
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r} branch={branch[:9]!r} err={err!r}"


def _probe_relative_root(root):
    module = _load(f"release_relative_{_BROKEN}")
    repo = root / "rel repo"
    shas = _seed(repo, 2)
    _git(repo, "tag", "v0.1.0", shas[0])
    remote = _bare(root / "remote.git")
    _git(repo, "remote", "add", "origin", str(remote))
    caller = root / "caller"
    caller.mkdir()
    elsewhere = root / "other"
    elsewhere.mkdir()
    rel = os.path.relpath(repo, caller)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--root", rel, "--apply"], caller)
    commands = _git_push_commands(out)
    command = commands[0] if len(commands) == 1 else ""
    proc = _run(command, elsewhere) if _anchored(command, repo.resolve()) else {"rc": -1, "out": "", "err": ""}
    branch = ""
    try:
        branch = _remote_branch(remote)
    except RuntimeError:
        pass
    ok = (rc == 0 and str(repo.resolve()) in command
          and "rel repo" in command
          and proc["rc"] == 0 and branch == shas[-1]
          and not list(elsewhere.iterdir()) and not list(caller.iterdir()))
    return ok, f"rc={rc} rel={rel!r} command={command!r} run={proc!r} err={err!r}"


def _probe_push_path_footer(root):
    module = _load(f"release_push_path_{_BROKEN}")
    repo = root / "repo"
    shas = _seed(repo, 3)
    _git(repo, "tag", "v0.1.0", shas[0])
    remote = _bare(root / "remote.git")
    _git(repo, "remote", "add", "origin", str(remote))
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--root", str(repo), "--apply", "--push"], cwd)
    commands = _git_push_commands(out)
    command = commands[0] if len(commands) == 1 else ""
    proc = _run(command, cwd) if _anchored(command, repo.resolve()) else {"rc": -1, "out": "", "err": ""}
    branch = ""
    try:
        branch = _remote_branch(remote)
    except RuntimeError:
        pass
    tags = _remote_tags(remote)
    ok = (rc == 0 and "pushed: ['v0.1.1', 'v0.1.2']" in out
          and "refs/tags/v0.1.1" in tags and "refs/tags/v0.1.2" in tags
          and proc["rc"] == 0 and branch == shas[-1]
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r} branch={branch[:9]!r} tags={tags!r} err={err!r}"


def _probe_refusals_command_free(root):
    module = _load(f"release_refusals_{_BROKEN}")
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)

    no_remote = root / "no_remote"
    shas = _seed(no_remote, 2)
    _git(no_remote, "tag", "v0.1.0", shas[0])
    a_rc, a_out, a_err = _call(
        module, ["--root", str(no_remote), "--apply", "--push"], cwd)

    stray = root / "stray"
    shas2 = _seed(stray, 2)
    _git(stray, "tag", "v0.1.0", shas2[0])
    _git(stray, "tag", "v0.1.9", shas2[1])
    b_rc, b_out, b_err = _call(module, ["--root", str(stray), "--apply"], cwd)

    missing = root / "missing"
    _seed(missing, 1)
    c_rc, c_out, c_err = _call(module, ["--root", str(missing), "--apply"], cwd)

    text = a_out + a_err + b_out + b_err + c_out + c_err
    ok = (a_rc == 1 and "no remote" in a_err
          and b_rc == 1 and "cannot place" in b_err
          and c_rc == 1 and "does not exist" in c_err
          and not _git_push_commands(text)
          and "next:" not in text
          and not list(cwd.iterdir()))
    return ok, (f"a={a_rc}/{a_err!r} b={b_rc}/{b_err!r} "
                f"c={c_rc}/{c_err!r} git_cmds={_git_push_commands(text)!r}")


def _probe_deterministic_and_invariants(root):
    module = _load(f"release_inv_{_BROKEN}")
    repo = root / "repo"
    shas = _seed(repo, 3)
    _git(repo, "tag", "v0.1.0", shas[0])
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    first = _call(module, ["--root", str(repo), "--apply"], cwd)
    second = _call(module, ["--root", str(repo), "--apply"], cwd)
    first_cmd = _git_push_commands(first[1])
    second_cmd = _git_push_commands(second[1])
    command = first_cmd[0] if len(first_cmd) == 1 else ""
    plan = _call(module, ["--root", str(repo), "--plan"], cwd)
    plan_release = _release_commands(plan[1])
    plan_cmd = plan_release[0] if len(plan_release) == 1 else ""
    ok = (first[0] == 0 and second[0] == 0
          and len(first_cmd) == 1 and first_cmd == second_cmd
          and _anchored(command, repo.resolve())
          and LEGACY not in first[1] and LEGACY not in second[1]
          and plan[0] == 0 and len(plan_release) == 1
          and plan_cmd.startswith("python3 " + str(SCRIPT) + " --apply ")
          and plan_cmd.endswith("--root " + shlex.quote(str(repo.resolve())))
          and not _git_push_commands(plan[1] + plan[2])
          and LEGACY not in plan[1] + plan[2]
          and not list(cwd.iterdir()))
    return ok, (f"cmds={first_cmd!r}/{second_cmd!r} plan_cmd={plan_cmd!r} "
                f"legacy={LEGACY in first[1] + second[1] + plan[1]}")


PROBES = (
    _probe_footer_command,
    _probe_command_pushes_commit,
    _probe_non_default_remote,
    _probe_spaced_apostrophe_root,
    _probe_relative_root,
    _probe_push_path_footer,
    _probe_refusals_command_free,
    _probe_deterministic_and_invariants,
)


_BROKEN = False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="release-push-remedy-"))
        try:
            ok, detail = probe(root)
            records.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "broken" if _BROKEN else "product"})
        except Exception as exc:
            records.append({"check": name, "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "broken" if _BROKEN else "product"})
        finally:
            shutil.rmtree(root, ignore_errors=True)
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"release_tags_push_commit_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
