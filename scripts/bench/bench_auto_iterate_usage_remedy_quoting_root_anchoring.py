#!/usr/bin/env python3
"""bench_auto_iterate_usage_remedy_quoting_root_anchoring — does auto_iterate quote anchored usage remedies?

    python3 scripts/bench/bench_auto_iterate_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-514/raw/samples.jsonl
    python3 scripts/bench/bench_auto_iterate_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. no arguments print the exact quoted anchored auto_iterate.py command with skill, eval and improve placeholders, keep the required diagnosis, drop the legacy usage block, exit 2, and leave the caller cwd empty
  2. missing required subsets with direct and equals-syntax flags resolve supplied paths, insert only missing placeholders, drop legacy usage, exit 2 and leave caller cwds empty
  3. invalid integer --rounds and float --pass-threshold values replace only the offending value with a quoted placeholder while preserving resolved sibling flags, keep the invalid-int/float diagnoses, drop legacy usage, exit 2 and leave caller cwds empty
  4. an unrecognized flag with supplied options drops that flag, preserves resolved options including --trail and --finding, keeps the unrecognized-arguments diagnosis, drops legacy usage, exits 2 and leaves caller cwds empty
  5. dangling value flags and equals-syntax invalid values print exact anchored commands with quoted placeholders preserving siblings; legacy usage is gone and caller cwds stay empty
  6. filling all placeholders and executing a printed command from another spaced cwd completes a pass and writes the trail while leaving caller cwds empty
  7. a copied plugin at a spaced/apostrophe path quotes its own script path in the no-argument refusal and executes its filled command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, keeps the existing missing-skill refusal remedy and command-free benign success; repeated two-root invalid-rounds refusals are byte-identical per root and isolated

`--broken` rewrites the copied plugin's top-level parser back to plain
argparse.ArgumentParser, restoring the legacy bare usage block.

The metric is `auto_iterate_usage_remedy_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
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
SCRIPT = ROOT / "skills" / "eval-runner" / "scripts" / "auto_iterate.py"

THRESHOLD = "auto_iterate_usage_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "no arguments print the exact quoted anchored auto_iterate.py command with skill, eval and improve placeholders, keep the required diagnosis, drop the legacy usage block, exit 2, and leave the caller cwd empty",
    "missing required subsets with direct and equals-syntax flags resolve supplied paths, insert only missing placeholders, drop legacy usage, exit 2 and leave caller cwds empty",
    "invalid integer --rounds and float --pass-threshold values replace only the offending value with a quoted placeholder while preserving resolved sibling flags, keep the invalid-int/float diagnoses, drop legacy usage, exit 2 and leave caller cwds empty",
    "an unrecognized flag with supplied options drops that flag, preserves resolved options including --trail and --finding, keeps the unrecognized-arguments diagnosis, drops legacy usage, exits 2 and leaves caller cwds empty",
    "dangling value flags and equals-syntax invalid values print exact anchored commands with quoted placeholders preserving siblings; legacy usage is gone and caller cwds stay empty",
    "filling all placeholders and executing a printed command from another spaced cwd completes a pass and writes the trail while leaving caller cwds empty",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in the no-argument refusal and executes its filled command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, keeps the existing missing-skill refusal remedy and command-free benign success; repeated two-root invalid-rounds refusals are byte-identical per root and isolated",
)

LEGACY_USAGE = ("usage: auto_iterate.py",)
PLACEHOLDER_SKILL = "<skill directory>"
PLACEHOLDER_EVAL = "<eval command>"
PLACEHOLDER_IMPROVE = "<improve command>"
PLACEHOLDER_ROUNDS = "<N>"
PLACEHOLDER_THRESHOLD = "<0.0-1.0>"
PLACEHOLDER_TRAIL = "<trail path>"
PLACEHOLDER_FINDING = "<finding>"

LEGACY_PARSER = "    p = argparse.ArgumentParser(description=__doc__)"
PRODUCT_PARSER = "    p = _AnchoredParser(description=__doc__)"

_BROKEN = False


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _fixture(root, name: str) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
    base = (pathlib.Path(root) / name).resolve()
    skill = base / "Skill it's.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text("CLEAN", encoding="utf-8")
    trail = base / "trail it's.md"
    return base, skill, trail


def _broken_script(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's an auto_iterate plugin").resolve()
    scripts = plugin / "skills" / "eval-runner" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    if PRODUCT_PARSER not in text:
        raise AssertionError("auto_iterate parser changed; update the bench control")
    text = text.replace(PRODUCT_PARSER, LEGACY_PARSER, 1)
    (scripts / "auto_iterate.py").write_text(text, encoding="utf-8")
    return scripts / "auto_iterate.py"


def _script(root=None) -> pathlib.Path:
    return _broken_script(root) if _BROKEN else SCRIPT


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _quote_arg(arg) -> str:
    text = str(arg)
    if text.startswith("<") and text.endswith(">"):
        return f'"{text}"'
    return shlex.quote(text)


def _expected(script: pathlib.Path, parts: list[str]) -> str:
    return " ".join(
        ["python3", _quote_arg(script.resolve())]
        + [_quote_arg(part) for part in parts])


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*auto_iterate\.py[^`\n]*)`", text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_USAGE if phrase in text]


def _run_printed(command: str, replacements: dict[str, str],
                 cwd: pathlib.Path):
    tokens = shlex.split(command)
    tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_no_arguments(root):
    script = _script(root)
    cwd = _cwd(root, "no arguments it's cwd")
    proc = _cli(script, [], cwd)
    out = proc.stderr + proc.stdout
    cmds = _commands(out)
    expected = _expected(script, [
        "--skill", PLACEHOLDER_SKILL, "--eval", PLACEHOLDER_EVAL,
        "--improve", PLACEHOLDER_IMPROVE])
    ok = (proc.returncode == 2 and cmds == [expected]
          and "required: --skill, --eval, --improve" in out
          and not _legacy(out) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"legacy={_legacy(out)!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_missing_required(root):
    script = _script(root)
    cwd = _cwd(root, "missing required it's cwd")
    base, skill, trail = _fixture(root, "missing required it's fixture")
    cases_all = (
        (["--skill", str(skill)], _expected(script, [
            "--skill", str(skill), "--eval", PLACEHOLDER_EVAL,
            "--improve", PLACEHOLDER_IMPROVE]),
         "required: --eval, --improve"),
        (["--eval", "echo 0.95", "--improve", "echo x"], _expected(script, [
            "--eval", "echo 0.95", "--improve", "echo x",
            "--skill", PLACEHOLDER_SKILL]),
         "required: --skill"),
        ([f"--skill={skill}", "--eval=echo 0.95"], _expected(script, [
            "--skill", str(skill), "--eval", "echo 0.95",
            "--improve", PLACEHOLDER_IMPROVE]),
         "required: --improve"),
    )
    details = []
    all_ok = True
    for args, expected, marker in cases_all:
        proc = _cli(script, args, cwd)
        out_text = proc.stderr + proc.stdout
        cmds = _commands(out_text)
        ok = (proc.returncode == 2 and cmds == [expected]
              and marker in out_text and not _legacy(out_text)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_invalid_int_and_float(root):
    script = _script(root)
    cwd = _cwd(root, "invalid values it's cwd")
    base, skill, trail = _fixture(root, "invalid values it's fixture")
    common = ["--skill", str(skill), "--eval", "echo 0.95",
              "--improve", "echo x"]
    def parts(extra):
        return ["--skill", str(skill), "--eval", "echo 0.95",
                "--improve", "echo x", *extra]
    cases_all = (
        (common + ["--rounds", "many"],
         parts(["--rounds", PLACEHOLDER_ROUNDS]), "invalid int value"),
        (common + ["--rounds="],
         parts(["--rounds", PLACEHOLDER_ROUNDS]), "invalid int value"),
        (common + ["--pass-threshold", "lots"],
         parts(["--pass-threshold", PLACEHOLDER_THRESHOLD]),
         "invalid float value"),
        (common + ["--pass-threshold="],
         parts(["--pass-threshold", PLACEHOLDER_THRESHOLD]),
         "invalid float value"),
        (common + ["--rounds", "2", "--pass-threshold", "many"],
         parts(["--rounds", "2", "--pass-threshold", PLACEHOLDER_THRESHOLD]),
         "invalid float value"),
    )
    details = []
    all_ok = True
    for args, expected_parts, marker in cases_all:
        proc = _cli(script, args, cwd)
        out_text = proc.stderr + proc.stdout
        cmds = _commands(out_text)
        expected = _expected(script, expected_parts)
        ok = (proc.returncode == 2 and cmds == [expected]
              and marker in out_text and not _legacy(out_text)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_unknown_flag(root):
    script = _script(root)
    cwd = _cwd(root, "unknown flag it's cwd")
    base, skill, trail = _fixture(root, "unknown flag it's fixture")
    args = ["--skill", str(skill), "--eval", "echo 0.95",
            "--improve", "echo x", "--rounds", "2",
            "--trail", str(trail), "--finding", "make it clear",
            "--bogus"]
    proc = _cli(script, args, cwd)
    out_text = proc.stderr + proc.stdout
    cmds = _commands(out_text)
    expected = _expected(script, [
        "--skill", str(skill), "--eval", "echo 0.95",
        "--improve", "echo x", "--rounds", "2",
        "--trail", str(trail), "--finding", "make it clear"])
    ok = (proc.returncode == 2 and cmds == [expected]
          and "unrecognized arguments: --bogus" in out_text
          and not _legacy(out_text) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"legacy={_legacy(out_text)!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_dangling_and_equals(root):
    script = _script(root)
    cwd = _cwd(root, "dangling it's cwd")
    base, skill, trail = _fixture(root, "dangling it's fixture")
    cases_all = (
        (["--skill"], _expected(script, [
            "--skill", PLACEHOLDER_SKILL, "--eval", PLACEHOLDER_EVAL,
            "--improve", PLACEHOLDER_IMPROVE])),
        (["--finding", "--rounds", "2"], _expected(script, [
            "--finding", PLACEHOLDER_FINDING, "--rounds", "2",
            "--skill", PLACEHOLDER_SKILL, "--eval", PLACEHOLDER_EVAL,
            "--improve", PLACEHOLDER_IMPROVE])),
        ([f"--skill={skill}", "--eval=echo 0.95", "--improve=echo x",
          f"--trail={trail}", "--rounds=bogus"], _expected(script, [
            "--skill", str(skill), "--eval", "echo 0.95",
            "--improve", "echo x", "--trail", str(trail),
            "--rounds", PLACEHOLDER_ROUNDS])),
    )
    details = []
    all_ok = True
    for args, expected in cases_all:
        proc = _cli(script, args, cwd)
        out_text = proc.stderr + proc.stdout
        cmds = _commands(out_text)
        ok = (proc.returncode == 2 and cmds == [expected]
              and not _legacy(out_text) and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_execute_placeholder(root):
    script = _script(root)
    cwd = _cwd(root, "execute it's cwd")
    base, skill, trail = _fixture(root, "execute it's fixture")
    args = ["--skill", str(skill), "--trail", str(trail)]
    proc = _cli(script, args, cwd)
    out_text = proc.stderr + proc.stdout
    cmds = _commands(out_text)
    expected = _expected(script, [
        "--skill", str(skill), "--trail", str(trail),
        "--eval", PLACEHOLDER_EVAL, "--improve", PLACEHOLDER_IMPROVE])
    ok = proc.returncode == 2 and cmds == [expected]
    detail = [f"exact={cmds == [expected]}"]
    if ok:
        run_cwd = _cwd(root, "execute run it's cwd")
        run = _run_printed(cmds[0], {
            "<eval command>": "echo 0.95",
            "<improve command>": "echo x",
        }, run_cwd)
        ok = (run.returncode == 0 and "PASS at round 1" in run.stdout
              and trail.is_file() and "auto-iterate start" in trail.read_text(encoding="utf-8")
              and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
        detail.append(f"run={run.returncode} trail={trail.is_file()}")
    return ok, " ".join(detail) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_copied_plugin_and_determinism(root):
    script = _script(root)
    cwd = _cwd(root, "copied usage it's cwd")
    base, skill, trail = _fixture(root, "copied usage it's fixture")
    proc = _cli(script, [], cwd)
    out_text = proc.stderr + proc.stdout
    cmds = _commands(out_text)
    quoted = (len(cmds) == 1
              and _quote_arg(script.resolve()) in cmds[0])
    executed = False
    run_cwd = _cwd(root, "copied usage run it's cwd")
    trail_run = _cli(script, ["--skill", str(skill),
                              "--trail", str(trail)], cwd)
    run_cmds = _commands(trail_run.stderr + trail_run.stdout)
    if len(run_cmds) == 1:
        run = _run_printed(run_cmds[0], {
            "<eval command>": "echo 0.95",
            "<improve command>": "echo x",
        }, run_cwd)
        executed = (run.returncode == 0 and "PASS at round 1" in run.stdout
                    and trail.is_file() and not list(run_cwd.iterdir()))
    live = SCRIPT.read_text(encoding="utf-8")
    helper = ("class _AnchoredParser(argparse.ArgumentParser):" in live
              and "def _usage_remedy(raw_argv: list[str]) -> str:" in live
              and PRODUCT_PARSER in live)
    legacy_absent = LEGACY_PARSER not in live
    refusal = _cli(script, ["--skill", str(base / "missing it's.md"),
                            "--eval", "echo 0.95", "--improve", "echo x"],
                   cwd)
    refusal_out = refusal.stderr + refusal.stdout
    refusal_ok = (refusal.returncode == 2
                  and "skill not found" in refusal_out
                  and len(_commands(refusal_out)) == 1
                  and not _legacy(refusal_out))
    benign = _cli(script, ["--skill", str(skill), "--eval", "echo 0.95",
                           "--improve", "echo x", "--trail", str(trail)],
                  cwd)
    clean = (benign.returncode == 0
             and "`" not in benign.stdout + benign.stderr
             and not _commands(benign.stdout + benign.stderr)
             and not list(cwd.iterdir()))

    base_a, skill_a, trail_a = _fixture(root, "first usage it's fixture")
    base_b, skill_b, trail_b = _fixture(root, "second usage it's fixture")
    def _invalid(skill_f, trail_f):
        return ["--skill", str(skill_f), "--eval", "echo 0.95",
                "--improve", "echo x", "--trail", str(trail_f),
                "--rounds", "bogus"]
    a1 = _cli(script, _invalid(skill_a, trail_a), cwd)
    a2 = _cli(script, _invalid(skill_a, trail_a), cwd)
    b1 = _cli(script, _invalid(skill_b, trail_b), cwd)
    out_a1 = a1.stderr + a1.stdout
    out_a2 = a2.stderr + a2.stdout
    out_b1 = b1.stderr + b1.stdout
    cmd_a = _commands(out_a1)
    cmd_b = _commands(out_b1)
    exp_a = _expected(script, [
        "--skill", str(skill_a), "--eval", "echo 0.95",
        "--improve", "echo x", "--trail", str(trail_a),
        "--rounds", PLACEHOLDER_ROUNDS])
    exp_b = _expected(script, [
        "--skill", str(skill_b), "--eval", "echo 0.95",
        "--improve", "echo x", "--trail", str(trail_b),
        "--rounds", PLACEHOLDER_ROUNDS])
    tok_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tok_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    isolated = (str(trail_a) in tok_a and str(trail_b) not in tok_a
                and str(trail_b) in tok_b and str(trail_a) not in tok_b)
    deterministic = (a1.returncode == a2.returncode == b1.returncode == 2
                     and out_a1 == out_a2 and out_a1 != out_b1
                     and cmd_a == [exp_a] and cmd_b == [exp_b]
                     and isolated)
    ok = (proc.returncode == 2 and quoted and executed and helper
          and legacy_absent and refusal_ok and clean and deterministic
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} quoted={quoted} executed={executed} "
                f"helper={helper} legacy_absent={legacy_absent} "
                f"refusal_ok={refusal_ok} clean={clean} "
                f"deterministic={deterministic} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_no_arguments,
    _probe_missing_required,
    _probe_invalid_int_and_float,
    _probe_unknown_flag,
    _probe_dangling_and_equals,
    _probe_execute_placeholder,
    _probe_copied_plugin_and_determinism,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e514-auto-iterate-usage-"))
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
    print("auto_iterate_usage_remedy_quoting_root_anchoring_accuracy="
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
