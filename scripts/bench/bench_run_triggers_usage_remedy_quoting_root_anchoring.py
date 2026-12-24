#!/usr/bin/env python3
"""bench_run_triggers_usage_remedy_quoting_root_anchoring — does run_triggers quote anchored usage remedies?

    python3 scripts/bench/bench_run_triggers_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-513/raw/samples.jsonl
    python3 scripts/bench/bench_run_triggers_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. no arguments print the exact quoted anchored run_triggers.py command with skill, queries and output placeholders, keep the required diagnosis, drop the legacy usage block, exit 2, and leave the caller cwd empty
  2. missing required subsets with direct and equals-syntax flags resolve supplied paths, insert only missing placeholders, drop legacy usage, exit 2 and leave caller cwds empty
  3. invalid integer --runs-per-query/--timeout/--workers and float --threshold values replace only the offending value with a quoted placeholder while preserving resolved sibling flags, keep the invalid-int/float diagnoses, drop legacy usage, exit 2 and leave caller cwds empty
  4. an unrecognized flag with supplied options drops that flag, preserves resolved options and --quiet, keeps the unrecognized-arguments diagnosis, drops legacy usage, exits 2 and leaves caller cwds empty
  5. dangling value flags and an equals-syntax invalid worker count print exact anchored commands with quoted placeholders preserving siblings; legacy usage is gone and caller cwds stay empty
  6. filling all placeholders and executing the printed no-argument command from another spaced cwd stages the trigger run under the output directory and leaves caller cwds empty
  7. a copied plugin at a spaced/apostrophe path quotes its own script path in the no-argument refusal and executes its filled command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, keeps existing refusal remedies and command-free benign success; repeated two-root invalid-worker refusals are byte-identical per root and isolated

`--broken` rewrites the copied plugin's top-level parser back to plain
argparse.ArgumentParser, restoring the legacy bare usage block.

The metric is `run_triggers_usage_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "eval-runner" / "scripts" / "run_triggers.py"

THRESHOLD = "run_triggers_usage_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "no arguments print the exact quoted anchored run_triggers.py command with skill, queries and output placeholders, keep the required diagnosis, drop the legacy usage block, exit 2, and leave the caller cwd empty",
    "missing required subsets with direct and equals-syntax flags resolve supplied paths, insert only missing placeholders, drop legacy usage, exit 2 and leave caller cwds empty",
    "invalid integer --runs-per-query/--timeout/--workers and float --threshold values replace only the offending value with a quoted placeholder while preserving resolved sibling flags, keep the invalid-int/float diagnoses, drop legacy usage, exit 2 and leave caller cwds empty",
    "an unrecognized flag with supplied options drops that flag, preserves resolved options and --quiet, keeps the unrecognized-arguments diagnosis, drops legacy usage, exits 2 and leaves caller cwds empty",
    "dangling value flags and an equals-syntax invalid worker count print exact anchored commands with quoted placeholders preserving siblings; legacy usage is gone and caller cwds stay empty",
    "filling all placeholders and executing the printed no-argument command from another spaced cwd stages the trigger run under the output directory and leaves caller cwds empty",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in the no-argument refusal and executes its filled command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, keeps existing refusal remedies and command-free benign success; repeated two-root invalid-worker refusals are byte-identical per root and isolated",
)

LEGACY_USAGE = ("usage: run_triggers.py",)
PLACEHOLDER_SKILL = "<skill directory>"
PLACEHOLDER_QUERIES = "<queries JSON file>"
PLACEHOLDER_OUT = "<output directory>"
PLACEHOLDER_N = "<N>"
PLACEHOLDER_THRESHOLD = "<0.0-1.0>"

VALID_SKILL = """---
name: demo
description: demo skill
---

body
"""
VALID_QUERIES = '[{"query": "hi", "should_trigger": true}]\n'

LEGACY_PARSER = "    p = argparse.ArgumentParser("
PRODUCT_PARSER = "    p = _AnchoredParser("

_BROKEN = False


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "CLAUDE_PLUGIN_ROOT", "METODOLOJI_PLUGIN_ROOT"):
        env.pop(key, None)
    return env


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _fixture(root, name: str) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path, pathlib.Path]:
    base = (pathlib.Path(root) / name).resolve()
    skill = base / "skill it's dir"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(VALID_SKILL, encoding="utf-8")
    queries = base / "queries it's.json"
    queries.write_text(VALID_QUERIES, encoding="utf-8")
    out = base / "out it's dir"
    out.mkdir()
    return base, skill, queries, out


def _broken_script(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a run_triggers plugin").resolve()
    scripts = plugin / "skills" / "eval-runner" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    if PRODUCT_PARSER not in text:
        raise AssertionError("run_triggers parser changed; update the bench control")
    text = text.replace(PRODUCT_PARSER, LEGACY_PARSER, 1)
    (scripts / "run_triggers.py").write_text(text, encoding="utf-8")
    return scripts / "run_triggers.py"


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
        r"`(python3 [^`\n]*run_triggers\.py[^`\n]*)`", text)]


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
        "--skill-path", PLACEHOLDER_SKILL, "--queries", PLACEHOLDER_QUERIES,
        "--output-dir", PLACEHOLDER_OUT])
    ok = (proc.returncode == 2 and cmds == [expected]
          and "required: --skill-path, --queries, --output-dir" in out
          and not _legacy(out) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"legacy={_legacy(out)!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_missing_required(root):
    script = _script(root)
    cwd = _cwd(root, "missing required it's cwd")
    base, skill, queries, out = _fixture(root, "missing required it's fixture")
    cases_all = (
        (["--skill-path", str(skill)], _expected(script, [
            "--skill-path", str(skill), "--queries", PLACEHOLDER_QUERIES,
            "--output-dir", PLACEHOLDER_OUT]),
         "required: --queries, --output-dir"),
        (["--queries", str(queries), "--output-dir", str(out)],
         _expected(script, [
             "--queries", str(queries), "--output-dir", str(out),
             "--skill-path", PLACEHOLDER_SKILL]),
         "required: --skill-path"),
        ([f"--skill-path={skill}", f"--queries={queries}"],
         _expected(script, [
             "--skill-path", str(skill), "--queries", str(queries),
             "--output-dir", PLACEHOLDER_OUT]),
         "required: --output-dir"),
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
    base, skill, queries, out = _fixture(root, "invalid values it's fixture")
    common = ["--skill-path", str(skill), "--queries", str(queries),
              "--output-dir", str(out)]
    def parts(extra):
        return ["--skill-path", str(skill), "--queries", str(queries),
                "--output-dir", str(out), *extra]
    cases_all = (
        (common + ["--runs-per-query", "many"],
         parts(["--runs-per-query", PLACEHOLDER_N]), "invalid int value"),
        (common + ["--timeout="],
         parts(["--timeout", PLACEHOLDER_N]), "invalid int value"),
        (common + ["--workers", "x", "--quiet"],
         parts(["--workers", PLACEHOLDER_N, "--quiet"]), "invalid int value"),
        (common + ["--threshold", "many"],
         parts(["--threshold", PLACEHOLDER_THRESHOLD]), "invalid float value"),
        (common + ["--threshold="],
         parts(["--threshold", PLACEHOLDER_THRESHOLD]), "invalid float value"),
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
    base, skill, queries, out = _fixture(root, "unknown flag it's fixture")
    args = ["--skill-path", str(skill), "--queries", str(queries),
            "--output-dir", str(out), "--runs-per-query", "2", "--quiet",
            "--bogus"]
    proc = _cli(script, args, cwd)
    out_text = proc.stderr + proc.stdout
    cmds = _commands(out_text)
    expected = _expected(script, [
        "--skill-path", str(skill), "--queries", str(queries),
        "--output-dir", str(out), "--runs-per-query", "2", "--quiet"])
    ok = (proc.returncode == 2 and cmds == [expected]
          and "unrecognized arguments: --bogus" in out_text
          and not _legacy(out_text) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"legacy={_legacy(out_text)!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_dangling_and_equals(root):
    script = _script(root)
    cwd = _cwd(root, "dangling it's cwd")
    base, skill, queries, out = _fixture(root, "dangling it's fixture")
    cases_all = (
        (["--queries"], _expected(script, [
            "--queries", PLACEHOLDER_QUERIES, "--skill-path",
            PLACEHOLDER_SKILL, "--output-dir", PLACEHOLDER_OUT])),
        (["--threshold", "--quiet"], _expected(script, [
            "--threshold", PLACEHOLDER_THRESHOLD, "--skill-path",
            PLACEHOLDER_SKILL, "--queries", PLACEHOLDER_QUERIES,
            "--output-dir", PLACEHOLDER_OUT, "--quiet"])),
        ([f"--skill-path={skill}", f"--queries={queries}",
          f"--output-dir={out}", "--workers=bogus"],
         _expected(script, [
             "--skill-path", str(skill), "--queries", str(queries),
             "--output-dir", str(out), "--workers", PLACEHOLDER_N])),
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
    base, skill, queries, out = _fixture(root, "execute it's fixture")
    proc = _cli(script, [], cwd)
    cmds = _commands(proc.stderr + proc.stdout)
    expected = _expected(script, [
        "--skill-path", PLACEHOLDER_SKILL, "--queries", PLACEHOLDER_QUERIES,
        "--output-dir", PLACEHOLDER_OUT])
    ok = proc.returncode == 2 and cmds == [expected]
    detail = [f"exact={cmds == [expected]}"]
    if ok:
        run_cwd = _cwd(root, "execute run it's cwd")
        run = _run_printed(cmds[0], {
            "<skill directory>": str(skill),
            "<queries JSON file>": str(queries),
            "<output directory>": str(out),
        }, run_cwd)
        results = list(out.rglob("triggers-result.json"))
        ok = (run.returncode == 0 and len(results) == 1
              and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
        detail.append(f"run={run.returncode} results={len(results)}")
    return ok, " ".join(detail) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_copied_plugin_and_determinism(root):
    script = _script(root)
    cwd = _cwd(root, "copied usage it's cwd")
    base, skill, queries, out = _fixture(root, "copied usage it's fixture")
    proc = _cli(script, [], cwd)
    out_text = proc.stderr + proc.stdout
    cmds = _commands(out_text)
    quoted = (len(cmds) == 1
              and _quote_arg(script.resolve()) in cmds[0])
    executed = False
    run_cwd = _cwd(root, "copied usage run it's cwd")
    if len(cmds) == 1:
        run = _run_printed(cmds[0], {
            "<skill directory>": str(skill),
            "<queries JSON file>": str(queries),
            "<output directory>": str(out),
        }, run_cwd)
        executed = (run.returncode == 0
                    and len(list(out.rglob("triggers-result.json"))) == 1
                    and not list(run_cwd.iterdir()))
    live = SCRIPT.read_text(encoding="utf-8")
    helper = ("class _AnchoredParser(argparse.ArgumentParser):" in live
              and "def _usage_remedy(raw_argv: list[str]) -> str:" in live
              and PRODUCT_PARSER in live)
    legacy_absent = LEGACY_PARSER not in live
    refusal = _cli(script, ["--skill-path", str(skill),
                            "--queries", str(base / "missing it's.json"),
                            "--output-dir", str(out)], cwd)
    refusal_out = refusal.stderr + refusal.stdout
    refusal_ok = (refusal.returncode == 2
                  and "queries file not found" in refusal_out
                  and len(_commands(refusal_out)) == 1)
    benign = _cli(script, ["--skill-path", str(skill),
                           "--queries", str(queries),
                           "--output-dir", str(out), "--quiet"], cwd)
    clean = (benign.returncode == 0
             and "`" not in benign.stdout + benign.stderr
             and not _commands(benign.stdout + benign.stderr)
             and not list(cwd.iterdir()))

    base_a, skill_a, queries_a, out_a = _fixture(root, "first usage it's fixture")
    base_b, skill_b, queries_b, out_b = _fixture(root, "second usage it's fixture")
    def _invalid(skill_f, queries_f, out_f):
        return ["--skill-path", str(skill_f), "--queries", str(queries_f),
                "--output-dir", str(out_f), "--workers", "bogus"]
    a1 = _cli(script, _invalid(skill_a, queries_a, out_a), cwd)
    a2 = _cli(script, _invalid(skill_a, queries_a, out_a), cwd)
    b1 = _cli(script, _invalid(skill_b, queries_b, out_b), cwd)
    out_a1 = a1.stderr + a1.stdout
    out_a2 = a2.stderr + a2.stdout
    out_b1 = b1.stderr + b1.stdout
    cmd_a = _commands(out_a1)
    cmd_b = _commands(out_b1)
    exp_a = _expected(script, [
        "--skill-path", str(skill_a), "--queries", str(queries_a),
        "--output-dir", str(out_a), "--workers", PLACEHOLDER_N])
    exp_b = _expected(script, [
        "--skill-path", str(skill_b), "--queries", str(queries_b),
        "--output-dir", str(out_b), "--workers", PLACEHOLDER_N])
    tok_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tok_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    isolated = (str(out_a) in tok_a and str(out_b) not in tok_a
                and str(out_b) in tok_b and str(out_a) not in tok_b)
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e513-run-triggers-usage-"))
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
    print("run_triggers_usage_remedy_quoting_root_anchoring_accuracy="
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
