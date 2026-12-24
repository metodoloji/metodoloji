#!/usr/bin/env python3
"""bench_auto_iterate_missing_skill_refusal_remedy_quoting_root_anchoring — does a missing --skill refusal quote a runnable command?

    python3 scripts/bench/bench_auto_iterate_missing_skill_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-496/raw/samples.jsonl
    python3 scripts/bench/bench_auto_iterate_missing_skill_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a missing --skill on spaced/apostrophe roots prints the exact quoted anchored auto_iterate.py command preserving the <skill directory> placeholder, quoted eval/improve commands, rounds, threshold, trail and finding, drops the bare refusal, and leaves the caller cwd empty
  2. replacing the placeholder with a real spaced/apostrophe skill and executing the printed command from another spaced cwd completes a pass and writes the trail while leaving caller cwds empty
  3. a copied plugin at a spaced/apostrophe path quotes its own auto_iterate.py path in the refusal and the printed command runs from another spaced cwd
  4. a valid skill invocation stays command-free while live source keeps _remedy_command with shlex-quoted script/eval/improve arguments and drops the bare refusal line
  5. repeated missing-skill refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own skill argument, and leave caller cwds empty

`--broken` replaces the helper with an empty string so the refusal keeps the legacy bare line.

The metric is `auto_iterate_missing_skill_refusal_remedy_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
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
AUTO = ROOT / "skills" / "eval-runner" / "scripts" / "auto_iterate.py"

THRESHOLD = (
    "auto_iterate_missing_skill_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "a missing --skill on spaced/apostrophe roots prints the exact quoted anchored auto_iterate.py command preserving the <skill directory> placeholder, quoted eval/improve commands, rounds, threshold, trail and finding, drops the bare refusal, and leaves the caller cwd empty",
    "replacing the placeholder with a real spaced/apostrophe skill and executing the printed command from another spaced cwd completes a pass and writes the trail while leaving caller cwds empty",
    "a copied plugin at a spaced/apostrophe path quotes its own auto_iterate.py path in the refusal and the printed command runs from another spaced cwd",
    "a valid skill invocation stays command-free while live source keeps _remedy_command with shlex-quoted script/eval/improve arguments and drops the bare refusal line",
    "repeated missing-skill refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own skill argument, and leave caller cwds empty",
)

PLACEHOLDER = '"<skill directory>"'
_BROKEN = False
_CACHE: dict[tuple[str, bool], object] = {}


def _load(script: pathlib.Path = AUTO):
    key = (str(script), _BROKEN)
    if key not in _CACHE:
        spec = importlib.util.spec_from_file_location(
            "auto_iterate_e496_" + str(abs(hash(key))), script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if _BROKEN:
            mod._remedy_command = lambda args: ""
        _CACHE[key] = mod
    return _CACHE[key]


def _root(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _skill(root, name: str = "it's a skill folder", text: str = "CLEAN") -> pathlib.Path:
    path = pathlib.Path(root) / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path.resolve()


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(r"`(python3 [^`\n]+?)`", text)]


def _call_main(mod, argv: list[str], cwd: pathlib.Path) -> tuple[int, str, str]:
    old = os.getcwd()
    os.chdir(cwd)
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = mod.main(argv)
    finally:
        os.chdir(old)
    return rc, out.getvalue(), err.getvalue()


def _argv(skill: pathlib.Path, trail: pathlib.Path | None = None,
          finding: str | None = None, rounds: str = "3",
          threshold: str = "0.8") -> list[str]:
    argv = [
        "--skill", str(skill),
        "--eval", "echo 0.95",
        "--improve", "echo improved",
        "--rounds", rounds,
        "--pass-threshold", threshold,
    ]
    if trail is not None:
        argv += ["--trail", str(trail)]
    if finding is not None:
        argv += ["--finding", finding]
    return argv


def _expected(script: pathlib.Path, skill: pathlib.Path,
              trail: pathlib.Path | None = None,
              finding: str | None = None, rounds: str = "3",
              threshold: str = "0.8") -> str:
    parts = [
        "python3", shlex.quote(str(script)),
        "--skill", PLACEHOLDER,
        "--eval", shlex.quote("echo 0.95"),
        "--improve", shlex.quote("echo improved"),
        "--rounds", shlex.quote(rounds),
        "--pass-threshold", shlex.quote(threshold),
    ]
    if trail is not None:
        parts += ["--trail", shlex.quote(str(trail))]
    if finding is not None:
        parts += ["--finding", shlex.quote(finding)]
    return " ".join(parts)


def _run_printed(command: str, skill: pathlib.Path, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    filled = command.replace(
        PLACEHOLDER, shlex.quote(str(skill)), 1)
    tokens = shlex.split(filled)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(
        tokens, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120, stdin=subprocess.DEVNULL,
        cwd=str(cwd))


def _probe_exact(root):
    mod = _load()
    cwd = _root(root, "it's caller cwd")
    missing = (pathlib.Path(root) / "first it's skill" / "SKILL.md").resolve()
    trail = (pathlib.Path(root) / "trail it's folder" / "trail.md").resolve()
    argv = _argv(missing, trail=trail, finding="tighten it's prose")
    rc, out, err = _call_main(mod, argv, cwd)
    line = err.strip().splitlines()[-1] if err.strip() else ""
    cmds = _commands(line)
    expected = _expected(AUTO.resolve(), missing, trail=trail,
                         finding="tighten it's prose")
    ok = (rc == 2 and len(cmds) == 1 and cmds[0] == expected
          and PLACEHOLDER in cmds[0]
          and shlex.split(cmds[0])[0] == "python3"
          and "skill not found" in line
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} line={line!r} cmds={cmds!r} expected={expected!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute(root):
    mod = _load()
    cwd = _root(root, "refusal it's cwd")
    run_cwd = _root(root, "other it's cwd")
    missing = (pathlib.Path(root) / "absent it's skill" / "SKILL.md").resolve()
    trail = (pathlib.Path(root) / "trail it's folder" / "trail.md").resolve()
    argv = _argv(missing, trail=trail)
    rc, _, err = _call_main(mod, argv, cwd)
    cmds = _commands(err)
    if len(cmds) != 1:
        return False, f"cmds={cmds!r} err={err!r}"
    skill = _skill(root, "real it's skill")
    proc = _run_printed(cmds[0], skill, run_cwd)
    trail_text = trail.read_text(encoding="utf-8") if trail.is_file() else ""
    ok = (rc == 2 and proc.returncode == 0
          and "PASS at round 1" in proc.stdout
          and "auto-iterate start" in trail_text
          and "score=0.95" in trail_text
          and not list(cwd.iterdir())
          and not list(run_cwd.iterdir()))
    return ok, (f"rc={rc} run_rc={proc.returncode} "
                f"stdout={proc.stdout.strip()!r} "
                f"trail_has_start={'auto-iterate start' in trail_text} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_copied_plugin(root):
    cwd = _root(root, "copied it's cwd")
    run_cwd = _root(root, "copied run it's cwd")
    plugin = (pathlib.Path(root) / "it's my plugin").resolve()
    scripts = plugin / "skills" / "eval-runner" / "scripts"
    scripts.mkdir(parents=True)
    copied = scripts / "auto_iterate.py"
    shutil.copy2(AUTO, copied)
    mod = _load(copied)
    missing = (pathlib.Path(root) / "missing it's skill" / "SKILL.md").resolve()
    trail = (pathlib.Path(root) / "copied trail it's folder" / "trail.md").resolve()
    rc, _, err = _call_main(mod, _argv(missing, trail=trail), cwd)
    cmds = _commands(err)
    expected = _expected(copied.resolve(), missing, trail=trail)
    skill = _skill(root, "copied real it's skill")
    proc = _run_printed(cmds[0], skill, run_cwd) if len(cmds) == 1 else None
    ok = (rc == 2 and len(cmds) == 1 and cmds[0] == expected
          and shlex.quote(str(copied)) in cmds[0]
          and proc is not None and proc.returncode == 0
          and "PASS at round 1" in proc.stdout
          and trail.is_file()
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"rc={rc} cmds={cmds!r} expected={expected!r} "
                f"run_rc={proc.returncode if proc else None}")


def _probe_benign_and_source(root):
    mod = _load()
    cwd = _root(root, "benign it's cwd")
    skill = _skill(root, "benign it's skill")
    trail = (pathlib.Path(root) / "benign it's trail.md").resolve()
    rc, out, err = _call_main(mod, _argv(skill, trail=trail), cwd)
    benign = (rc == 0 and "`" not in out and "`" not in err
              and "python3" not in out and "python3" not in err
              and "--skill" not in err
              and not list(cwd.iterdir()))
    source = AUTO.read_text(encoding="utf-8")
    legacy_absent = 'print(f"skill not found: {args.skill}", file=sys.stderr)' not in source
    helper = all(token in source for token in (
        "def _remedy_command(args)", "_SELF = Path(__file__).resolve()",
        "shlex.quote(str(_SELF))", '"--skill", \'"<skill directory>"\'',
        "shlex.quote(str(args.eval))", "shlex.quote(str(args.improve))"))
    ok = benign and legacy_absent and helper
    return ok, (f"benign={benign} rc={rc} legacy_absent={legacy_absent} "
                f"helper={helper} out={out.strip()!r} err={err.strip()!r}")


def _probe_two_roots_deterministic(root):
    mod = _load()
    cwd = _root(root, "determinism it's cwd")
    miss_a = (pathlib.Path(root) / "first it's skill" / "SKILL.md").resolve()
    miss_b = (pathlib.Path(root) / "second it's skill" / "SKILL.md").resolve()
    trail_a = (pathlib.Path(root) / "a it's trail.md").resolve()
    trail_b = (pathlib.Path(root) / "b it's trail.md").resolve()
    argv_a = _argv(miss_a, trail=trail_a)
    argv_b = _argv(miss_b, trail=trail_b)
    rc1, _, err1 = _call_main(mod, argv_a, cwd)
    rc2, _, err2 = _call_main(mod, argv_a, cwd)
    rc3, _, err3 = _call_main(mod, argv_b, cwd)
    cmd_a = _commands(err1)[0] if len(_commands(err1)) == 1 else ""
    cmd_b = _commands(err3)[0] if len(_commands(err3)) == 1 else ""
    tok_a = shlex.split(cmd_a) if cmd_a else []
    tok_b = shlex.split(cmd_b) if cmd_b else []
    ok = (rc1 == rc2 == rc3 == 2 and err1 == err2 and err1 != err3
          and str(miss_a) not in tok_a and str(miss_b) not in tok_b
          and tok_a == shlex.split(_expected(AUTO.resolve(), miss_a,
                                             trail=trail_a))
          and tok_b == shlex.split(_expected(AUTO.resolve(), miss_b,
                                             trail=trail_b))
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={err1 == err2} differs={err1 != err3} "
                f"cmd_a={cmd_a!r} cmd_b={cmd_b!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact,
    _probe_execute,
    _probe_copied_plugin,
    _probe_benign_and_source,
    _probe_two_roots_deterministic,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _CACHE.clear()
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="e496-auto-refusal-"))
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
    print("auto_iterate_missing_skill_refusal_remedy_quoting_root_anchoring_accuracy="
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
