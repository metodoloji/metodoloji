#!/usr/bin/env python3
"""bench_run_evals_usage_remedy_quoting_root_anchoring — does run_evals quote anchored usage remedies?

    python3 scripts/bench/bench_run_evals_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-512/raw/samples.jsonl
    python3 scripts/bench/bench_run_evals_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. no arguments print the exact quoted anchored run_evals.py command with cases, skill, output and project-root placeholders, keep the required diagnosis, drop the legacy usage block, exit 2, and leave the caller cwd empty
  2. missing required subsets with direct and equals-syntax flags resolve supplied paths, derive the project root from --cases or keep a supplied root, insert only missing placeholders, drop legacy usage, exit 2 and leave caller cwds empty
  3. invalid --mode choices and invalid or empty integer --runs/--timeout/--workers values replace only the offending value with a quoted placeholder while preserving resolved sibling flags, keep the choice/invalid-int diagnoses, drop legacy usage, exit 2 and leave caller cwds empty
  4. an unrecognized flag with supplied options drops that flag, preserves resolved options and --quiet, keeps the unrecognized-arguments diagnosis, drops legacy usage, exits 2 and leaves caller cwds empty
  5. dangling value flags and an equals-syntax invalid mode print exact anchored commands with quoted placeholders preserving siblings; legacy usage is gone and caller cwds stay empty
  6. filling all placeholders and executing the printed no-argument command from another spaced cwd stages the eval run under the output directory and leaves caller cwds empty
  7. a copied plugin at a spaced/apostrophe path quotes its own script path in the no-argument refusal and executes its filled command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, and benign quiet success stays command-free; repeated two-root invalid-mode refusals are byte-identical per root and isolated

`--broken` rewrites the copied plugin's top-level parser back to plain
argparse.ArgumentParser, restoring the legacy bare usage block.

The metric is `run_evals_usage_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "eval-runner" / "scripts" / "run_evals.py"

THRESHOLD = "run_evals_usage_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "no arguments print the exact quoted anchored run_evals.py command with cases, skill, output and project-root placeholders, keep the required diagnosis, drop the legacy usage block, exit 2, and leave the caller cwd empty",
    "missing required subsets with direct and equals-syntax flags resolve supplied paths, derive the project root from --cases or keep a supplied root, insert only missing placeholders, drop legacy usage, exit 2 and leave caller cwds empty",
    "invalid --mode choices and invalid or empty integer --runs/--timeout/--workers values replace only the offending value with a quoted placeholder while preserving resolved sibling flags, keep the choice/invalid-int diagnoses, drop legacy usage, exit 2 and leave caller cwds empty",
    "an unrecognized flag with supplied options drops that flag, preserves resolved options and --quiet, keeps the unrecognized-arguments diagnosis, drops legacy usage, exits 2 and leaves caller cwds empty",
    "dangling value flags and an equals-syntax invalid mode print exact anchored commands with quoted placeholders preserving siblings; legacy usage is gone and caller cwds stay empty",
    "filling all placeholders and executing the printed no-argument command from another spaced cwd stages the eval run under the output directory and leaves caller cwds empty",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in the no-argument refusal and executes its filled command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, and benign quiet success stays command-free; repeated two-root invalid-mode refusals are byte-identical per root and isolated",
)

LEGACY_USAGE = ("usage: run_evals.py",)
PLACEHOLDER_CASES = "<cases.json>"
PLACEHOLDER_SKILL = "<skill directory>"
PLACEHOLDER_OUT = "<output directory>"
PLACEHOLDER_ROOT = "<project-root>"
PLACEHOLDER_MODE = "<quality|baseline|variant>"
PLACEHOLDER_N = "<N>"

LEGACY_PARSER = "    p = argparse.ArgumentParser("
PRODUCT_PARSER = "    p = _AnchoredParser("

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


def _fixture(root, name: str) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path, pathlib.Path]:
    base = (pathlib.Path(root) / name).resolve()
    cases = base / "cases it's.json"
    cases.parent.mkdir(parents=True, exist_ok=True)
    cases.write_text(json.dumps({"cases": [
        {"id": "c1", "input": "do it's thing", "rubric": ["names the file"]},
    ]}), encoding="utf-8")
    skill = base / "skill it's dir"
    skill.mkdir()
    (skill / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    out = base / "out it's dir"
    out.mkdir()
    return base, cases, skill, out


def _broken_script(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a run_evals plugin").resolve()
    scripts = plugin / "skills" / "eval-runner" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    if PRODUCT_PARSER not in text:
        raise AssertionError("run_evals parser changed; update the bench control")
    text = text.replace(PRODUCT_PARSER, LEGACY_PARSER, 1)
    (scripts / "run_evals.py").write_text(text, encoding="utf-8")
    return scripts / "run_evals.py"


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
        r"`(python3 [^`\n]*run_evals\.py[^`\n]*)`", text)]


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
        "--cases", PLACEHOLDER_CASES, "--skill-path", PLACEHOLDER_SKILL,
        "--output-dir", PLACEHOLDER_OUT, "--project-root", PLACEHOLDER_ROOT])
    ok = (proc.returncode == 2 and cmds == [expected]
          and "required: --cases, --skill-path, --output-dir" in out
          and not _legacy(out) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"legacy={_legacy(out)!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_missing_required(root):
    script = _script(root)
    cwd = _cwd(root, "missing required it's cwd")
    base, cases, skill, out = _fixture(root, "missing required it's fixture")
    cases_cmd = _expected(script, [
        "--cases", str(cases), "--skill-path", PLACEHOLDER_SKILL,
        "--output-dir", PLACEHOLDER_OUT, "--project-root", str(base)])
    skill_out_cmd = _expected(script, [
        "--skill-path", str(skill), "--output-dir", str(out),
        "--cases", PLACEHOLDER_CASES, "--project-root", PLACEHOLDER_ROOT])
    eq_cmd = _expected(script, [
        "--cases", str(cases), "--skill-path", str(skill),
        "--output-dir", PLACEHOLDER_OUT, "--project-root", str(base)])
    cases_all = (
        (["--cases", str(cases)], cases_cmd, "required: --skill-path, --output-dir"),
        (["--skill-path", str(skill), "--output-dir", str(out)], skill_out_cmd,
         "required: --cases"),
        ([f"--cases={cases}", f"--skill-path={skill}"], eq_cmd,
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


def _probe_invalid_choice_and_int(root):
    script = _script(root)
    cwd = _cwd(root, "invalid values it's cwd")
    base, cases, skill, out = _fixture(root, "invalid values it's fixture")
    common = ["--cases", str(cases), "--skill-path", str(skill),
              "--output-dir", str(out), "--project-root", str(base)]
    cases_all = (
        (common + ["--mode", "bogus"],
         ["--cases", str(cases), "--skill-path", str(skill),
          "--output-dir", str(out), "--mode", PLACEHOLDER_MODE,
          "--project-root", str(base)],
         "invalid choice"),
        (common + ["--runs", "many"],
         ["--cases", str(cases), "--skill-path", str(skill),
          "--output-dir", str(out), "--runs", PLACEHOLDER_N,
          "--project-root", str(base)],
         "invalid int value"),
        (common + ["--timeout="],
         ["--cases", str(cases), "--skill-path", str(skill),
          "--output-dir", str(out), "--timeout", PLACEHOLDER_N,
          "--project-root", str(base)],
         "invalid int value"),
        (common + ["--workers", "x", "--quiet"],
         ["--cases", str(cases), "--skill-path", str(skill),
          "--output-dir", str(out), "--workers", PLACEHOLDER_N, "--quiet",
          "--project-root", str(base)],
         "invalid int value"),
    )
    details = []
    all_ok = True
    for args, parts, marker in cases_all:
        proc = _cli(script, args, cwd)
        out_text = proc.stderr + proc.stdout
        cmds = _commands(out_text)
        expected = _expected(script, parts)
        ok = (proc.returncode == 2 and cmds == [expected]
              and marker in out_text and not _legacy(out_text)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_unknown_flag(root):
    script = _script(root)
    cwd = _cwd(root, "unknown flag it's cwd")
    base, cases, skill, out = _fixture(root, "unknown flag it's fixture")
    args = ["--cases", str(cases), "--skill-path", str(skill),
            "--output-dir", str(out), "--mode", "baseline", "--quiet",
            "--runtime", "--project-root", str(base)]
    proc = _cli(script, args, cwd)
    out_text = proc.stderr + proc.stdout
    cmds = _commands(out_text)
    expected = _expected(script, [
        "--cases", str(cases), "--skill-path", str(skill),
        "--output-dir", str(out), "--mode", "baseline", "--quiet",
        "--project-root", str(base)])
    ok = (proc.returncode == 2 and cmds == [expected]
          and "unrecognized arguments: --runtime" in out_text
          and not _legacy(out_text) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"legacy={_legacy(out_text)!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_dangling_and_equals(root):
    script = _script(root)
    cwd = _cwd(root, "dangling it's cwd")
    base, cases, skill, out = _fixture(root, "dangling it's fixture")
    cases_all = (
        (["--cases"], _expected(script, [
            "--cases", PLACEHOLDER_CASES, "--skill-path", PLACEHOLDER_SKILL,
            "--output-dir", PLACEHOLDER_OUT, "--project-root",
            PLACEHOLDER_ROOT])),
        (["--label", "--quiet"], _expected(script, [
            "--label", "<label>",
            "--cases", PLACEHOLDER_CASES, "--skill-path", PLACEHOLDER_SKILL,
            "--output-dir", PLACEHOLDER_OUT, "--quiet", "--project-root",
            PLACEHOLDER_ROOT])),
        ([f"--cases={cases}", f"--skill-path={skill}", f"--output-dir={out}",
          "--mode=bogus"], _expected(script, [
            "--cases", str(cases), "--skill-path", str(skill),
            "--output-dir", str(out), "--mode", PLACEHOLDER_MODE,
            "--project-root", str(base)])),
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
    base, cases, skill, out = _fixture(root, "execute it's fixture")
    proc = _cli(script, [], cwd)
    cmds = _commands(proc.stderr + proc.stdout)
    expected = _expected(script, [
        "--cases", PLACEHOLDER_CASES, "--skill-path", PLACEHOLDER_SKILL,
        "--output-dir", PLACEHOLDER_OUT, "--project-root", PLACEHOLDER_ROOT])
    ok = proc.returncode == 2 and cmds == [expected]
    detail = [f"exact={cmds == [expected]}"]
    if ok:
        run_cwd = _cwd(root, "execute run it's cwd")
        run = _run_printed(cmds[0], {
            "<cases.json>": str(cases),
            "<skill directory>": str(skill),
            "<output directory>": str(out),
            "<project-root>": str(base),
        }, run_cwd)
        summaries = list(out.rglob("run.json"))
        ok = (run.returncode == 0 and len(summaries) == 1
              and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
        detail.append(f"run={run.returncode} run_json={len(summaries)}")
    return ok, " ".join(detail) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_copied_plugin_and_determinism(root):
    script = _script(root)
    cwd = _cwd(root, "copied usage it's cwd")
    base, cases, skill, out = _fixture(root, "copied usage it's fixture")
    proc = _cli(script, [], cwd)
    out_text = proc.stderr + proc.stdout
    cmds = _commands(out_text)
    quoted = (len(cmds) == 1
              and _quote_arg(script.resolve()) in cmds[0])
    executed = False
    run_cwd = _cwd(root, "copied usage run it's cwd")
    if len(cmds) == 1:
        run = _run_printed(cmds[0], {
            "<cases.json>": str(cases),
            "<skill directory>": str(skill),
            "<output directory>": str(out),
            "<project-root>": str(base),
        }, run_cwd)
        executed = (run.returncode == 0
                    and len(list(out.rglob("run.json"))) == 1
                    and not list(run_cwd.iterdir()))
    live = SCRIPT.read_text(encoding="utf-8")
    helper = ("class _AnchoredParser(argparse.ArgumentParser):" in live
              and "def _usage_remedy(raw_argv: list[str]) -> str:" in live
              and PRODUCT_PARSER in live)
    legacy_absent = LEGACY_PARSER not in live
    benign = _cli(script, ["--cases", str(cases), "--skill-path", str(skill),
                           "--output-dir", str(out), "--project-root", str(base),
                           "--quiet"], cwd)
    clean = (benign.returncode == 0
             and "`" not in benign.stdout + benign.stderr
             and not _commands(benign.stdout + benign.stderr)
             and not list(cwd.iterdir()))

    base_a, cases_a, skill_a, out_a = _fixture(root, "first usage it's fixture")
    base_b, cases_b, skill_b, out_b = _fixture(root, "second usage it's fixture")
    def _invalid(cases_f, skill_f, out_f, base_f):
        return ["--cases", str(cases_f), "--skill-path", str(skill_f),
                "--output-dir", str(out_f), "--mode", "bogus",
                "--project-root", str(base_f)]
    a1 = _cli(script, _invalid(cases_a, skill_a, out_a, base_a), cwd)
    a2 = _cli(script, _invalid(cases_a, skill_a, out_a, base_a), cwd)
    b1 = _cli(script, _invalid(cases_b, skill_b, out_b, base_b), cwd)
    out_a1 = a1.stderr + a1.stdout
    out_a2 = a2.stderr + a2.stdout
    out_b1 = b1.stderr + b1.stdout
    cmd_a = _commands(out_a1)
    cmd_b = _commands(out_b1)
    exp_a = _expected(script, [
        "--cases", str(cases_a), "--skill-path", str(skill_a),
        "--output-dir", str(out_a), "--mode", PLACEHOLDER_MODE,
        "--project-root", str(base_a)])
    exp_b = _expected(script, [
        "--cases", str(cases_b), "--skill-path", str(skill_b),
        "--output-dir", str(out_b), "--mode", PLACEHOLDER_MODE,
        "--project-root", str(base_b)])
    tok_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tok_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    isolated = (str(base_a) in tok_a and str(base_b) not in tok_a
                and str(base_b) in tok_b and str(base_a) not in tok_b)
    deterministic = (a1.returncode == a2.returncode == b1.returncode == 2
                     and out_a1 == out_a2 and out_a1 != out_b1
                     and cmd_a == [exp_a] and cmd_b == [exp_b]
                     and isolated)
    ok = (proc.returncode == 2 and quoted and executed and helper
          and legacy_absent and clean and deterministic
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} quoted={quoted} executed={executed} "
                f"helper={helper} legacy_absent={legacy_absent} "
                f"clean={clean} deterministic={deterministic} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_no_arguments,
    _probe_missing_required,
    _probe_invalid_choice_and_int,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e512-run-evals-usage-"))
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
    print("run_evals_usage_remedy_quoting_root_anchoring_accuracy="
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
