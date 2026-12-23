#!/usr/bin/env python3
"""bench_auto_iterate_skill_placeholder_quoting — is {skill} quoted for the shell?

    python3 scripts/bench/bench_auto_iterate_skill_placeholder_quoting.py --samples docs/experiments/E-487/raw/samples.jsonl
    python3 scripts/bench/bench_auto_iterate_skill_placeholder_quoting.py --broken   # rule-7 control

Probes:
  1. _render_command quotes a spaced/apostrophe skill path exactly once per {skill}, leaves ordinary paths bare, and preserves the argument as one token
  2. _run executes an eval command on a spaced/apostrophe skill path, reads the path as one argv entry, and returns the printed score
  3. _apply_improvement reads and rewrites a spaced/apostrophe skill path through an improve command that takes {skill} as one argument
  4. main completes a pass and a regression revert with spaced/apostrophe skill paths while keeping the trail and caller cwd clean
  5. live source keeps shlex.quote in _render_command and routes _run through it, and repeated renders on two spaced/apostrophe paths are byte-identical

`--broken` restores the pre-fix raw string replacement
(`cmd.replace("{skill}", skill)`).

The metric is `auto_iterate_skill_placeholder_quoting_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import shlex
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
AUTO = ROOT / "skills" / "eval-runner" / "scripts" / "auto_iterate.py"

THRESHOLD = "auto_iterate_skill_placeholder_quoting_accuracy == 1.0"

PROBE_NAMES = (
    "_render_command quotes a spaced/apostrophe skill path exactly once per {skill}, leaves ordinary paths bare, and preserves the argument as one token",
    "_run executes an eval command on a spaced/apostrophe skill path, reads the path as one argv entry, and returns the printed score",
    "_apply_improvement reads and rewrites a spaced/apostrophe skill path through an improve command that takes {skill} as one argument",
    "main completes a pass and a regression revert with spaced/apostrophe skill paths while keeping the trail and caller cwd clean",
    "live source keeps shlex.quote in _render_command and routes _run through it, and repeated renders on two spaced/apostrophe paths are byte-identical",
)

_BROKEN = False
_AI = None


def _load():
    global _AI
    if _AI is None:
        spec = importlib.util.spec_from_file_location("auto_iterate_e487", AUTO)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if _BROKEN:
            mod._render_command = lambda cmd, skill: cmd.replace("{skill}", str(skill))
        _AI = mod
    return _AI


def _root(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _skill(root, name: str = "it's a skill folder", file: str = "SKILL.md",
           text: str = "CLEAN") -> pathlib.Path:
    path = pathlib.Path(root) / name / file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path.resolve()


def _probe_render(root):
    ai = _load()
    spaced = _skill(root)
    plain = pathlib.Path(root) / "plain" / "SKILL.md"
    plain.parent.mkdir(parents=True, exist_ok=True)
    plain.write_text("CLEAN", encoding="utf-8")
    one = "echo {skill}"
    rendered = ai._render_command(one, str(spaced))
    tokens = shlex.split(rendered)
    plain_rendered = ai._render_command(one, str(plain))
    twice = ai._render_command(f"{one} {one}", str(spaced))
    expected_quoted = shlex.quote(str(spaced))
    ok = (rendered == f"echo {expected_quoted}"
          and tokens == ["echo", str(spaced)]
          and plain_rendered == f"echo {plain}"
          and twice.count(expected_quoted) == 2
          and "{skill}" not in rendered)
    return ok, (f"rendered={rendered!r} tokens={tokens!r} "
                f"plain={plain_rendered!r} twice={twice!r}")


def _probe_run(root):
    ai = _load()
    skill = _skill(root)
    py = shlex.quote(sys.executable)
    eval_cmd = (
        f"{py} -c \"import sys; print(0.75 if open(sys.argv[1], "
        f"encoding='utf-8').read().strip() == 'CLEAN' else 0.0)\" {{skill}}")
    rc, out = ai._run(eval_cmd, str(skill))
    ok = rc == 0 and out.strip() == "0.75"
    return ok, f"rc={rc} out={out.strip()!r} skill={skill}"


def _probe_improve(root):
    ai = _load()
    skill = _skill(root, text="OLD")
    py = shlex.quote(sys.executable)
    improve_cmd = (
        f"{py} -c \"import sys; data=open(sys.argv[1], encoding='utf-8').read(); "
        f"print('NEW' if data == 'OLD' else 'BAD')\" {{skill}}")
    ok, detail = ai._apply_improvement(skill, improve_cmd)
    text = skill.read_text(encoding="utf-8").strip()
    result = ok is True and text == "NEW"
    return result, f"ok={ok} text={text!r} detail={detail!r}"


def _probe_main(root):
    ai = _load()
    cwd = _root(root, "it's caller cwd")
    old_cwd = os.getcwd()
    os.chdir(cwd)
    try:
        skill = _skill(root, text="CLEAN")
        py = shlex.quote(sys.executable)
        eval_cmd = (
            f"{py} -c \"import sys; print('0.3' if 'BROKEN' in "
            f"open(sys.argv[1], encoding='utf-8').read() else '0.9')\" {{skill}}")
        improve_cmd = (
            f"{py} -c \"print('BROKEN skill')\"")
        trail = _root(root, "trail it's folder") / "trail.md"
        rc_pass = ai.main([
            "--skill", str(skill), "--eval", "echo 0.95",
            "--improve", "echo x", "--rounds", "2",
            "--pass-threshold", "0.9", "--trail", str(trail),
        ])
        trail_pass = trail.read_text(encoding="utf-8")
        trail.unlink()
        rc_revert = ai.main([
            "--skill", str(skill), "--eval", eval_cmd,
            "--improve", improve_cmd, "--rounds", "1",
            "--pass-threshold", "0.95", "--trail", str(trail),
        ])
        trail_revert = trail.read_text(encoding="utf-8")
        files = sorted(p.name for p in cwd.iterdir())
        ok = (rc_pass == 0 and rc_revert == 1
              and skill.read_text(encoding="utf-8").strip() == "CLEAN"
              and "auto-iterate start" in trail_pass
              and "auto-iterate start" in trail_revert
              and not files)
        return ok, (f"rc_pass={rc_pass} rc_revert={rc_revert} "
                    f"skill={skill.read_text(encoding='utf-8').strip()!r} "
                    f"cwd_files={files!r}")
    finally:
        os.chdir(old_cwd)


def _probe_source(root):
    ai = _load()
    source = AUTO.read_text(encoding="utf-8")
    helpers = ("import shlex" in source
               and "shlex.quote(str(skill))" in source
               and "real = _render_command(cmd, skill)" in source
               and "cmd.replace(\"{skill}\", skill)" not in source)
    first = (pathlib.Path(root) / "first it's skill" / "SKILL.md").resolve()
    second = (pathlib.Path(root) / "second it's skill" / "SKILL.md").resolve()
    a1 = ai._render_command("echo {skill}", str(first))
    a2 = ai._render_command("echo {skill}", str(first))
    b1 = ai._render_command("echo {skill}", str(second))
    tokens_a = shlex.split(a1)
    tokens_b = shlex.split(b1)
    ok = (helpers and a1 == a2 and a1 != b1
          and tokens_a == ["echo", str(first)]
          and tokens_b == ["echo", str(second)])
    return ok, (f"helpers={helpers} repeat_equal={a1 == a2} "
                f"differs={a1 != b1} tokens_a={tokens_a!r}")


PROBES = (
    _probe_render,
    _probe_run,
    _probe_improve,
    _probe_main,
    _probe_source,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e487-auto-iterate-"))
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
    print("auto_iterate_skill_placeholder_quoting_accuracy="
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
