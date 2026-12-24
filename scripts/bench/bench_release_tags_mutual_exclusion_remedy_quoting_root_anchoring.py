#!/usr/bin/env python3
"""bench_release_tags_mutual_exclusion_remedy_quoting_root_anchoring — is release-tags' --plan/--apply refusal a runnable command?

    python3 scripts/bench/bench_release_tags_mutual_exclusion_remedy_quoting_root_anchoring.py --samples docs/experiments/E-500/raw/samples.jsonl
    python3 scripts/bench/bench_release_tags_mutual_exclusion_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. release-tags with both --plan and --apply on a spaced/apostrophe repository prints the exact quoted anchored --apply command with resolved --root, drops the legacy bare wording, creates no tags, and leaves the caller cwd empty
  2. executing the printed mutual-exclusion remedy from another spaced cwd creates the planned tags in the diagnosed repository and leaves caller cwds empty
  3. the refusal preserves --push, a non-default --remote, and --move-mismatched in the anchored command while dropping --plan
  4. a copied release-tags.py plugin at a spaced/apostrophe path quotes its own script path in the refusal and executes its printed remedy from another spaced cwd
  5. live source keeps the computed remedy flags and drops the legacy bare line; the plan-only footer stays anchored and a baseline refusal stays command-free; caller cwds stay empty
  6. repeated refusals across two spaced/apostrophe repositories are byte-identical per repository, anchor each command at its own quoted script and root, and leave caller cwds empty

`--broken` rewrites a copied script's mutual-exclusion block back to the
legacy bare `ERROR: --plan and --apply are mutually exclusive` line.

The metric is `release_tags_mutual_exclusion_remedy_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only (uses local git repositories).
"""

from __future__ import annotations

import argparse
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
VERSIONING = ROOT / "scripts" / "versioning.py"

THRESHOLD = (
    "release_tags_mutual_exclusion_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "release-tags with both --plan and --apply on a spaced/apostrophe repository prints the exact quoted anchored --apply command with resolved --root, drops the legacy bare wording, creates no tags, and leaves the caller cwd empty",
    "executing the printed mutual-exclusion remedy from another spaced cwd creates the planned tags in the diagnosed repository and leaves caller cwds empty",
    "the refusal preserves --push, a non-default --remote, and --move-mismatched in the anchored command while dropping --plan",
    "a copied release-tags.py plugin at a spaced/apostrophe path quotes its own script path in the refusal and executes its printed remedy from another spaced cwd",
    "live source keeps the computed remedy flags and drops the legacy bare line; the plan-only footer stays anchored and a baseline refusal stays command-free; caller cwds stay empty",
    "repeated refusals across two spaced/apostrophe repositories are byte-identical per repository, anchor each command at its own quoted script and root, and leave caller cwds empty",
)

LEGACY_OUTPUT = "mutually exclusive\n"
LEGACY_SOURCE = 'print("ERROR: --plan and --apply are mutually exclusive", file=sys.stderr)'

_ENV = {**os.environ,
        "GIT_AUTHOR_NAME": "bench", "GIT_AUTHOR_EMAIL": "bench@example.invalid",
        "GIT_COMMITTER_NAME": "bench",
        "GIT_COMMITTER_EMAIL": "bench@example.invalid",
        "METODOLOJI_BLACKBOARD_BACKEND": "json"}
for _key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
    _ENV.pop(_key, None)

_BROKEN = False


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _git(root: pathlib.Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True,
                          text=True, encoding="utf-8", errors="replace",
                          env=_ENV, stdin=subprocess.DEVNULL)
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
    _git(root, "tag", "v0.1.0", shas[0])
    return shas


def _target(repo: pathlib.Path, tag: str) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}"],
        cwd=repo, capture_output=True, text=True, env=_ENV,
        stdin=subprocess.DEVNULL)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _tags(repo: pathlib.Path) -> list[str]:
    return sorted(_git(repo, "tag", "--list").splitlines())


def _copy_plugin(root, broken: bool = False) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a tag plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy2(VERSIONING, scripts / "versioning.py")
    text = SCRIPT.read_text(encoding="utf-8")
    if broken:
        old = (
            '        remedy_flags = ["--apply"] + (["--push"] if args.push else [])\n'
            '        print("ERROR: --plan and --apply are mutually exclusive — run "\n'
            '              f"`{_remedy(root, args, *remedy_flags)}`", file=sys.stderr)\n')
        new = '        print("ERROR: --plan and --apply are mutually exclusive", file=sys.stderr)\n'
        if old not in text:
            raise AssertionError("release-tags mutual-exclusion block changed; update bench control")
        text = text.replace(old, new, 1)
    target = scripts / "release-tags.py"
    target.write_text(text, encoding="utf-8")
    return target


def _script(root) -> pathlib.Path:
    return _copy_plugin(root, True) if _BROKEN else SCRIPT


def _cli(script: pathlib.Path, args: list[str],
         cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_ENV)


def _run_printed(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_ENV)


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*release-tags\.py[^`\n]*)`", text)]


def _expected(script: pathlib.Path, repo: pathlib.Path, flags: list[str],
              remote: str | None = None, move: bool = False) -> str:
    parts = ["python3", shlex.quote(str(script.resolve())), *flags,
             "--root", shlex.quote(str(repo.resolve()))]
    if remote is not None:
        parts += ["--remote", shlex.quote(remote)]
    if move:
        parts.append("--move-mismatched")
    return " ".join(parts)


def _legacy(out: str) -> bool:
    return LEGACY_OUTPUT in out


def _probe_exact_refusal(root):
    repo = (pathlib.Path(root) / "first it's repo")
    shas = _seed(repo, 3)
    script = _script(root)
    cwd = _cwd(root, "exact cwd")
    proc = _cli(script, ["--root", str(repo), "--plan", "--apply"], cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(script, repo, ["--apply"])
    ok = (proc.returncode == 1 and len(cmds) == 1
          and cmds[0] == expected
          and "--plan" not in cmds[0]
          and "--apply" in cmds[0]
          and not _legacy(out)
          and _tags(repo) == ["v0.1.0"]
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={_legacy(out)} tags={_tags(repo)} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_printed(root):
    repo = (pathlib.Path(root) / "exec it's repo")
    shas = _seed(repo, 3)
    script = _script(root)
    cwd = _cwd(root, "exec cwd")
    proc = _cli(script, ["--root", str(repo), "--plan", "--apply"], cwd)
    cmds = _commands(proc.stdout + proc.stderr)
    if len(cmds) != 1:
        return False, f"cmds={cmds!r}"
    call_cwd = _cwd(root, "other call cwd")
    run = _run_printed(cmds[0], call_cwd)
    ok = (run.returncode == 0
          and _target(repo, "v0.1.1") == shas[1]
          and _target(repo, "v0.1.2") == shas[2]
          and not list(call_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"run_rc={run.returncode} v011={_target(repo, 'v0.1.1') == shas[1]} "
                f"v012={_target(repo, 'v0.1.2') == shas[2]} "
                f"cwd_empty={not list(call_cwd.iterdir())} err={run.stderr[:120]!r}")


def _probe_flag_preservation(root):
    repo = (pathlib.Path(root) / "flags it's repo")
    _seed(repo, 2)
    script = _script(root)
    cwd = _cwd(root, "flags cwd")
    proc = _cli(script, [
        "--root", str(repo), "--plan", "--apply", "--push",
        "--remote", "upstream", "--move-mismatched",
    ], cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(script, repo, ["--apply", "--push"],
                         remote="upstream", move=True)
    tokens = shlex.split(cmds[0]) if len(cmds) == 1 else []
    isolated_root = str(repo.resolve()) in tokens
    ok = (proc.returncode == 1 and len(cmds) == 1
          and cmds[0] == expected
          and "--plan" not in tokens
          and tokens.count("--apply") == 1
          and tokens.count("--push") == 1
          and "upstream" in tokens
          and "--move-mismatched" in tokens
          and isolated_root
          and not _legacy(out)
          and _tags(repo) == ["v0.1.0"]
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"tokens={tokens!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_copied_plugin(root):
    plugin_script = _copy_plugin(root, _BROKEN)
    repo = (pathlib.Path(root) / "copied it's repo")
    shas = _seed(repo, 2)
    cwd = _cwd(root, "copied cwd")
    proc = _cli(plugin_script, ["--root", str(repo), "--plan", "--apply"], cwd)
    cmds = _commands(proc.stdout + proc.stderr)
    if len(cmds) != 1:
        return False, f"rc={proc.returncode} cmds={cmds!r}"
    script_path = str(plugin_script.resolve())
    expected = _expected(plugin_script, repo, ["--apply"])
    call_cwd = _cwd(root, "other copied cwd")
    run = _run_printed(cmds[0], call_cwd)
    ok = (proc.returncode == 1 and cmds[0] == expected
          and script_path in shlex.split(cmds[0])
          and run.returncode == 0
          and _target(repo, "v0.1.1") == shas[1]
          and not list(call_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} script_quoted={script_path in shlex.split(cmds[0])} "
                f"run_rc={run.returncode} tag={_target(repo, 'v0.1.1') == shas[1]} "
                f"cwd_empty={not list(call_cwd.iterdir())}")


def _probe_source_and_benign(root):
    repo = (pathlib.Path(root) / "source it's repo")
    _seed(repo, 2)
    cwd = _cwd(root, "source cwd")
    script = SCRIPT
    plan = _cli(script, ["--root", str(repo), "--plan"], cwd)
    plan_cmds = _commands(plan.stdout)
    plan_expected = _expected(script, repo, ["--apply"])
    bad = _cli(script, ["--root", str(repo), "--baseline", "v9.9.9"], cwd)
    bad_out = bad.stdout + bad.stderr
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = LEGACY_SOURCE not in source
    helpers = all(token in source for token in (
        'remedy_flags = ["--apply"] + (["--push"] if args.push else [])',
        "f\"`{_remedy(root, args, *remedy_flags)}`\"",
    ))
    benign_bad = (bad.returncode == 1 and "baseline tag" in bad_out
                  and "`" not in bad_out and not _legacy(bad_out))
    ok = (plan.returncode == 0 and plan_cmds == [plan_expected]
          and legacy_absent and helpers and benign_bad
          and not list(cwd.iterdir()))
    return ok, (f"plan_rc={plan.returncode} plan_exact={plan_cmds == [plan_expected]} "
                f"legacy_absent={legacy_absent} helpers={helpers} "
                f"bad_command_free={benign_bad} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _script(root)
    repo_a = (pathlib.Path(root) / "first it's repo")
    repo_b = (pathlib.Path(root) / "second it's repo")
    _seed(repo_a, 2)
    _seed(repo_b, 2)
    cwd = _cwd(root, "determinism cwd")
    first = _cli(script, ["--root", str(repo_a), "--plan", "--apply"], cwd)
    second = _cli(script, ["--root", str(repo_a), "--plan", "--apply"], cwd)
    third = _cli(script, ["--root", str(repo_b), "--plan", "--apply"], cwd)
    first_out = first.stdout + first.stderr
    second_out = second.stdout + second.stderr
    third_out = third.stdout + third.stderr
    cmd_a = _commands(first_out)
    cmd_b = _commands(third_out)
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    script_path = str(script.resolve())
    root_a = str(repo_a.resolve())
    root_b = str(repo_b.resolve())
    isolated = (script_path in tokens_a and script_path in tokens_b
                and root_a in tokens_a and root_b in tokens_b
                and root_a not in tokens_b and root_b not in tokens_a)
    ok = (first.returncode == second.returncode == third.returncode == 1
          and first_out == second_out
          and first_out != third_out
          and isolated
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first_out == second_out} "
                f"differs={first_out != third_out} isolated={isolated} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_refusal,
    _probe_execute_printed,
    _probe_flag_preservation,
    _probe_copied_plugin,
    _probe_source_and_benign,
    _probe_two_roots_deterministic,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="e500-release-tags-"))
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
    print("release_tags_mutual_exclusion_remedy_quoting_root_anchoring_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
