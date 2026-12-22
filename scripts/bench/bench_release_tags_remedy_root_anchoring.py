#!/usr/bin/env python3
"""bench_release_tags_remedy_root_anchoring — do release-tags' printed remedies run from another cwd?

    python3 scripts/bench/bench_release_tags_remedy_root_anchoring.py --samples docs/experiments/E-456/raw/samples.jsonl
    python3 scripts/bench/bench_release_tags_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the plan-only footer names an anchored --apply command carrying the resolved --root
  2. running the printed --apply command from another cwd creates the planned tags in that repo
  3. the blocked misplaced-tag refusal names an anchored --apply --move-mismatched command and leaves no tag created
  4. running the printed move command from another cwd re-points the misplaced tag
  5. the not-pushed footer names an anchored --apply --push command that publishes tags from another cwd
  6. a non-default --remote is preserved in the push remedy and publishes to that remote
  7. legacy bare option wording is gone, unplaceable-tag refusals stay command-free, and the caller cwd stays empty
  8. repeated plan runs are deterministic and a repository root with spaces round-trips through the printed command

`--broken` monkeypatches the module's `_remedy` helper to return the pre-fix
bare option spelling, restoring the non-runnable remedy.

The metric is `release_tags_remedy_root_anchoring_accuracy`.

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

THRESHOLD = "release_tags_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "the plan-only footer names an anchored --apply command carrying the resolved --root",
    "running the printed --apply command from another cwd creates the planned tags in that repo",
    "the blocked misplaced-tag refusal names an anchored --apply --move-mismatched command and leaves no tag created",
    "running the printed move command from another cwd re-points the misplaced tag",
    "the not-pushed footer names an anchored --apply --push command that publishes tags from another cwd",
    "a non-default --remote is preserved in the push remedy and publishes to that remote",
    "legacy bare option wording is gone, unplaceable-tag refusals stay command-free, and the caller cwd stays empty",
    "repeated plan runs are deterministic and a repository root with spaces round-trips through the printed command",
)

LEGACY = (
    "(use --apply)",
    "re-run with --move-mismatched to re-point them",
    "(use --push to publish the tags)",
    "`--apply`",
    "`--push`",
    "`--move-mismatched`",
)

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
        def fake(root, args, *flags):
            if flags:
                return " ".join(flags)
            return "--apply"
        module._remedy = fake


def _git(root: pathlib.Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True,
                          text=True, encoding="utf-8", env=_ENV,
                          stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {proc.stdout}{proc.stderr}")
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


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _call(module, argv: list[str], cwd) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old_argv = sys.argv
    old_cwd = os.getcwd()
    sys.argv = ["release-tags.py", *argv]
    os.chdir(str(cwd))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = module.main(argv)
            except SystemExit as exc:
                rc = 0 if exc.code is None else int(exc.code)
    finally:
        os.chdir(old_cwd)
        sys.argv = old_argv
    return rc, out.getvalue(), err.getvalue()


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*release-tags\.py [^`\n]+?)`", text)]


def _anchored(command: str, root: pathlib.Path, *needles: str) -> bool:
    return (bool(command)
            and command.startswith("python3 " + str(SCRIPT))
            and f"--root {shlex.quote(str(root))}" in command
            and all(needle in command for needle in needles))


def _first(text: str) -> str:
    commands = _commands(text)
    return commands[0] if len(commands) == 1 else ""


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_ENV)
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _target(root: pathlib.Path, tag: str) -> str:
    return _git(root, "rev-parse", "-q", "--verify",
                f"refs/tags/{tag}^{{commit}}", check=False) if False else _git_opt(
        root, "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}")


def _git_opt(root: pathlib.Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True,
                          text=True, encoding="utf-8", env=_ENV,
                          stdin=subprocess.DEVNULL)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _probe_plan_footer(root):
    module = _load(f"release_plan_{_BROKEN}")
    repo = pathlib.Path(root) / "repo"
    shas = _seed(repo, 4)
    _git(repo, "tag", "v0.1.0", shas[0])
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--root", str(repo), "--plan"], cwd)
    command = _first(out)
    ok = (rc == 0 and "plan only" in out
          and _anchored(command, repo.resolve(), "--apply")
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} out_tail={out.splitlines()[-2:]!r}"


def _probe_plan_runs_from_elsewhere(root):
    module = _load(f"release_apply_{_BROKEN}")
    repo = pathlib.Path(root) / "repo"
    shas = _seed(repo, 4)
    _git(repo, "tag", "v0.1.0", shas[0])
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, _ = _call(module, ["--root", str(repo), "--plan"], cwd)
    command = _first(out)
    proc = _run(command, cwd) if _anchored(command, repo.resolve(), "--apply") else {"rc": -1, "out": "", "err": ""}
    created = [tag for tag in ("v0.1.1", "v0.1.2", "v0.1.3")
               if _target(repo, tag) == shas[int(tag[-1])]]
    ok = (rc == 0 and proc["rc"] == 0 and len(created) == 3
          and "not pushed" in proc["out"]
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} run={proc!r} created={created!r}"


def _probe_blocked_move(root):
    module = _load(f"release_blocked_{_BROKEN}")
    repo = pathlib.Path(root) / "repo"
    shas = _seed(repo, 4)
    _git(repo, "tag", "v0.1.0", shas[0])
    _git(repo, "tag", "-a", "v0.1.1", "-m", "wrong", shas[3])
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--root", str(repo), "--apply"], cwd)
    command = _first(err)
    ok = (rc == 1 and "move-mismatched" in err
          and _anchored(command, repo.resolve(), "--apply", "--move-mismatched")
          and _target(repo, "v0.1.1") == shas[3]
          and _target(repo, "v0.1.2") == ""
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} command={command!r}"


def _probe_move_runs(root):
    module = _load(f"release_move_{_BROKEN}")
    repo = pathlib.Path(root) / "repo"
    shas = _seed(repo, 4)
    _git(repo, "tag", "v0.1.0", shas[0])
    _git(repo, "tag", "-a", "v0.1.1", "-m", "wrong", shas[3])
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--root", str(repo), "--apply"], cwd)
    command = _first(err)
    proc = _run(command, cwd) if _anchored(command, repo.resolve(), "--move-mismatched") else {"rc": -1, "out": "", "err": ""}
    ok = (rc == 1 and proc["rc"] == 0
          and _target(repo, "v0.1.1") == shas[1]
          and _target(repo, "v0.1.2") == shas[2]
          and "re-pointed: ['v0.1.1']" in proc["out"]
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} run={proc!r} tag={_target(repo, 'v0.1.1')[:9] if False else ''}"


def _probe_not_pushed_and_push(root):
    module = _load(f"release_push_{_BROKEN}")
    repo = pathlib.Path(root) / "repo"
    shas = _seed(repo, 3)
    _git(repo, "tag", "v0.1.0", shas[0])
    remote = pathlib.Path(root) / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True,
                   env=_ENV, capture_output=True)
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-q", "origin", "main", "refs/tags/v0.1.0")
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    first = _run(" ".join(["python3", str(SCRIPT), "--root", str(repo), "--apply"]), cwd)
    command = _first(first["out"])
    proc = _run(command, cwd) if _anchored(command, repo.resolve(), "--apply", "--push") else {"rc": -1, "out": "", "err": ""}
    published = _git(remote, "for-each-ref", "--format=%(refname)", "refs/tags")
    ok = (first["rc"] == 0 and "not pushed" in first["out"]
          and proc["rc"] == 0 and "pushed:" in proc["out"]
          and "refs/tags/v0.1.1" in published and "refs/tags/v0.1.2" in published
          and not list(cwd.iterdir()))
    return ok, f"first={first!r} command={command!r} proc={proc!r}"


def _probe_non_default_remote(root):
    module = _load(f"release_remote_{_BROKEN}")
    repo = pathlib.Path(root) / "repo"
    shas = _seed(repo, 3)
    _git(repo, "tag", "v0.1.0", shas[0])
    remote = pathlib.Path(root) / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True,
                   env=_ENV, capture_output=True)
    _git(repo, "remote", "add", "upstream", str(remote))
    _git(repo, "push", "-q", "upstream", "main", "refs/tags/v0.1.0")
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    first = _run(" ".join(["python3", str(SCRIPT), "--root", str(repo),
                           "--apply", "--remote", "upstream"]), cwd)
    command = _first(first["out"])
    proc = _run(command, cwd) if _anchored(command, repo.resolve(), "--remote upstream", "--push") else {"rc": -1, "out": "", "err": ""}
    published = _git(remote, "for-each-ref", "--format=%(refname)", "refs/tags")
    ok = (first["rc"] == 0 and "--remote upstream" in command
          and proc["rc"] == 0 and "refs/tags/v0.1.1" in published
          and not list(cwd.iterdir()))
    return ok, f"first={first!r} command={command!r} proc={proc!r}"


def _probe_legacy_and_unplaceable(root):
    module = _load(f"release_legacy_{_BROKEN}")
    repo = pathlib.Path(root) / "repo"
    shas = _seed(repo, 3)
    _git(repo, "tag", "v0.1.0", shas[0])
    _git(repo, "tag", "v0.1.9", shas[1])
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    plan = _call(module, ["--root", str(repo), "--plan"], cwd)
    legacy = [phrase for phrase in LEGACY if phrase in (plan[1] + plan[2])]
    apply = _call(module, ["--root", str(repo), "--apply"], cwd)
    ok = (plan[0] == 0 and not legacy
          and apply[0] == 1 and "cannot place" in apply[2]
          and not _commands(apply[1] + apply[2])
          and not list(cwd.iterdir()))
    return ok, f"plan_rc={plan[0]} legacy={legacy!r} apply_rc={apply[0]} err={apply[2]!r}"


def _probe_deterministic_and_spaces(root):
    module = _load(f"release_spaces_{_BROKEN}")
    repo = pathlib.Path(root) / "my repo"
    shas = _seed(repo, 3)
    _git(repo, "tag", "v0.1.0", shas[0])
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    first = _call(module, ["--root", str(repo), "--plan"], cwd)
    second = _call(module, ["--root", str(repo), "--plan"], cwd)
    command = _first(first[1])
    proc = _run(command, cwd) if _anchored(command, repo.resolve(), "--apply") else {"rc": -1, "out": "", "err": ""}
    ok = (first == second and first[0] == 0
          and proc["rc"] == 0 and _target(repo, "v0.1.2") == shas[2]
          and not list(cwd.iterdir()))
    return ok, f"deterministic={first == second} command={command!r} run={proc!r}"


PROBES = (
    _probe_plan_footer,
    _probe_plan_runs_from_elsewhere,
    _probe_blocked_move,
    _probe_move_runs,
    _probe_not_pushed_and_push,
    _probe_non_default_remote,
    _probe_legacy_and_unplaceable,
    _probe_deterministic_and_spaces,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="release-tags-remedy-"))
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
    print(f"release_tags_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
