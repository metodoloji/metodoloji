#!/usr/bin/env python3
"""bench_prepass_cases_usage_remedy_quoting_root_anchoring — does prepass_cases quote anchored usage remedies?

    python3 scripts/bench/bench_prepass_cases_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-509/raw/samples.jsonl
    python3 scripts/bench/bench_prepass_cases_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. no arguments print the exact quoted anchored prepass_cases.py command with cases and run-dir placeholders, keep the required diagnosis, drop the legacy usage block, exit 2, and leave the caller cwd empty
  2. missing --run-dir and missing --cases refusals preserve the supplied path and insert only the missing placeholder, drop the legacy usage block, exit 2, and leave the caller cwd empty
  3. an unknown flag after valid inputs and --config keeps the supplied options and drops the unknown flag; the unrecognized-arguments diagnosis is kept, legacy usage is gone, and the caller cwd stays empty
  4. dangling --cases and --run-dir flags print exact anchored commands with both placeholders; equals-syntax inputs preserve their values while filling the missing placeholder; legacy usage is gone and caller cwds stay empty
  5. filling both placeholders and executing the printed command from another spaced cwd builds grade-cases.json and leaves caller cwds empty, while a malformed cases file stays a command-free exit-4 error
  6. a copied plugin at a spaced/apostrophe path quotes its own script path in the no-argument refusal and its filled command executes; the live source keeps the anchored parser and remedy helper, drops the legacy parser literal, and benign success stays command-free
  7. repeated no-argument refusals across two spaced/apostrophe roots are byte-identical per root and leave caller cwds empty

`--broken` rewrites the copied plugin's parser back to plain
argparse.ArgumentParser, restoring the legacy bare usage block.

The metric is `prepass_cases_usage_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "eval-runner" / "scripts" / "prepass_cases.py"

THRESHOLD = "prepass_cases_usage_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "no arguments print the exact quoted anchored prepass_cases.py command with cases and run-dir placeholders, keep the required diagnosis, drop the legacy usage block, exit 2, and leave the caller cwd empty",
    "missing --run-dir and missing --cases refusals preserve the supplied path and insert only the missing placeholder, drop the legacy usage block, exit 2, and leave the caller cwd empty",
    "an unknown flag after valid inputs and --config keeps the supplied options and drops the unknown flag; the unrecognized-arguments diagnosis is kept, legacy usage is gone, and the caller cwd stays empty",
    "dangling --cases and --run-dir flags print exact anchored commands with both placeholders; equals-syntax inputs preserve their values while filling the missing placeholder; legacy usage is gone and caller cwds stay empty",
    "filling both placeholders and executing the printed command from another spaced cwd builds grade-cases.json and leaves caller cwds empty, while a malformed cases file stays a command-free exit-4 error",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in the no-argument refusal and its filled command executes; the live source keeps the anchored parser and remedy helper, drops the legacy parser literal, and benign success stays command-free",
    "repeated no-argument refusals across two spaced/apostrophe roots are byte-identical per root and leave caller cwds empty",
)

LEGACY_USAGE = ("usage: prepass_cases.py",)
PLACEHOLDER_CASES = "<cases.json>"
PLACEHOLDER_RUN = "<run-dir>"
PLACEHOLDER_OUT = "<grade-cases.json>"
PLACEHOLDER_CONFIG = "<name>"

LEGACY_PARSER = "    parser = argparse.ArgumentParser(description=__doc__)"
PRODUCT_PARSER = "    parser = _AnchoredParser(description=__doc__)"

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


def _make_run(base: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    cases = base / "cases it's.json"
    cases.write_text(json.dumps({"cases": [
        {"id": "c1", "input": "do it's thing",
         "rubric": ["names the file", "reports the count"]},
    ]}), encoding="utf-8")
    run = base / "run it's dir"
    case = run / "quality" / "c1"
    case.mkdir(parents=True)
    (run / "run.json").write_text(json.dumps({"configs": ["quality"]}),
                                  encoding="utf-8")
    (case / "transcript.jsonl").write_text(
        '{"type":"message"}\n', encoding="utf-8")
    (case / "prompt.txt").write_text("do it's thing", encoding="utf-8")
    return cases, run


def _broken_script(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a prepass plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    if PRODUCT_PARSER not in text:
        raise AssertionError("prepass_cases parser changed; update the bench control")
    text = text.replace(PRODUCT_PARSER, LEGACY_PARSER, 1)
    (scripts / "prepass_cases.py").write_text(text, encoding="utf-8")
    return scripts / "prepass_cases.py"


def _script(root=None) -> pathlib.Path:
    return _broken_script(root) if _BROKEN else SCRIPT


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _expected(script: pathlib.Path, parts: list[str]) -> str:
    return " ".join(
        ["python3", shlex.quote(str(script.resolve()))]
        + [shlex.quote(part) for part in parts])


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*prepass_cases\.py[^`\n]*)`", text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_USAGE if phrase in text]


def _run_printed(command: str, replacements: dict[str, str],
                 cwd: pathlib.Path):
    tokens = shlex.split(command)
    tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_no_arguments(root):
    script = _script(root)
    cwd = _cwd(root, "no arguments it's cwd")
    proc = _cli(script, [], cwd)
    out = proc.stderr + proc.stdout
    cmds = _commands(out)
    expected = _expected(script, ["--cases", PLACEHOLDER_CASES,
                                  "--run-dir", PLACEHOLDER_RUN])
    ok = (proc.returncode == 2 and cmds == [expected]
          and "required: --cases, --run-dir" in out
          and not _legacy(out) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"legacy={_legacy(out)!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_missing_one(root):
    script = _script(root)
    cwd = _cwd(root, "missing one it's cwd")
    base = (pathlib.Path(root) / "missing one it's base").resolve()
    base.mkdir()
    cases, run = _make_run(base)
    details = []
    all_ok = True
    for args, parts, marker in (
        (["--cases", str(cases)],
         ["--cases", str(cases), "--run-dir", PLACEHOLDER_RUN],
         "required: --run-dir"),
        (["--run-dir", str(run)],
         ["--run-dir", str(run), "--cases", PLACEHOLDER_CASES],
         "required: --cases"),
    ):
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        cmds = _commands(out)
        expected = _expected(script, parts)
        ok = (proc.returncode == 2 and cmds == [expected]
              and marker in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_unknown_flag(root):
    script = _script(root)
    cwd = _cwd(root, "unknown flag it's cwd")
    base = (pathlib.Path(root) / "unknown flag it's base").resolve()
    base.mkdir()
    cases, run = _make_run(base)
    args = ["--cases", str(cases), "--run-dir", str(run),
            "--config", "quality", "--nope", "--out", str(base / "out it's.json")]
    proc = _cli(script, args, cwd)
    out = proc.stderr + proc.stdout
    cmds = _commands(out)
    expected = _expected(
        script, ["--cases", str(cases), "--run-dir", str(run),
                 "--config", "quality", "--out", str(base / "out it's.json")])
    ok = (proc.returncode == 2 and cmds == [expected]
          and "unrecognized arguments: --nope" in out
          and not _legacy(out) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"legacy={_legacy(out)!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_dangling_and_equals(root):
    script = _script(root)
    cwd = _cwd(root, "dangling it's cwd")
    base = (pathlib.Path(root) / "dangling it's base").resolve()
    base.mkdir()
    cases, run = _make_run(base)
    details = []
    all_ok = True
    expected_cases = _expected(script, ["--cases", PLACEHOLDER_CASES,
                                        "--run-dir", PLACEHOLDER_RUN])
    expected_run = _expected(script, ["--run-dir", PLACEHOLDER_RUN,
                                      "--cases", PLACEHOLDER_CASES])
    for args, expected in ((["--cases"], expected_cases),
                           (["--run-dir"], expected_run)):
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        cmds = _commands(out)
        ok = (proc.returncode == 2 and cmds == [expected]
              and "expected one argument" in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{args[0]}:rc={proc.returncode} exact={cmds == [expected]}")

    eq_args = [f"--cases={cases}"]
    proc_eq = _cli(script, eq_args, cwd)
    out_eq = proc_eq.stderr + proc_eq.stdout
    cmds_eq = _commands(out_eq)
    expected_eq = _expected(script, ["--cases", str(cases),
                                     "--run-dir", PLACEHOLDER_RUN])
    ok_eq = (proc_eq.returncode == 2 and cmds_eq == [expected_eq]
             and not _legacy(out_eq) and not list(cwd.iterdir()))
    all_ok = all_ok and ok_eq
    details.append(f"equals:rc={proc_eq.returncode} exact={cmds_eq == [expected_eq]}")

    empty_args = [f"--run-dir={run}", "--cases", ""]
    proc_empty = _cli(script, empty_args, cwd)
    out_empty = proc_empty.stderr + proc_empty.stdout
    cmds_empty = _commands(out_empty)
    expected_empty = _expected(script, ["--run-dir", str(run),
                                        "--cases", PLACEHOLDER_CASES])
    ok_empty = (proc_empty.returncode == 2 and cmds_empty == [expected_empty]
                and not _legacy(out_empty) and not list(cwd.iterdir()))
    all_ok = all_ok and ok_empty
    details.append(f"empty:rc={proc_empty.returncode} exact={cmds_empty == [expected_empty]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_execute_and_malformed(root):
    script = _script(root)
    cwd = _cwd(root, "execute it's cwd")
    base = (pathlib.Path(root) / "execute it's base").resolve()
    base.mkdir()
    cases, run = _make_run(base)
    proc = _cli(script, [], cwd)
    cmds = _commands(proc.stderr + proc.stdout)
    expected = _expected(script, ["--cases", PLACEHOLDER_CASES,
                                  "--run-dir", PLACEHOLDER_RUN])
    ok = proc.returncode == 2 and cmds == [expected]
    out_file = run / "grade-cases.json"
    if ok:
        run_cwd = _cwd(root, "execute run it's cwd")
        run_proc = _run_printed(cmds[0], {PLACEHOLDER_CASES: str(cases),
                                          PLACEHOLDER_RUN: str(run)}, run_cwd)
        payload = {}
        if out_file.is_file():
            payload = json.loads(out_file.read_text(encoding="utf-8"))
        ok = (run_proc.returncode == 0
              and payload.get("schema") == "metodoloji.grade-cases/v1"
              and len(payload.get("cases", [])) == 1
              and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
    bad = base / "bad cases.json"
    bad.write_text('{"cases": "nope"}', encoding="utf-8")
    malformed = _cli(script, ["--cases", str(bad), "--run-dir", str(run)], cwd)
    malformed_out = malformed.stderr + malformed.stdout
    malformed_ok = (malformed.returncode == 4
                    and "cases file must be" in malformed_out
                    and not _commands(malformed_out)
                    and not list(cwd.iterdir()))
    return ok and malformed_ok, (f"exact={cmds == [expected]} "
                                 f"malformed={malformed.returncode} "
                                 f"cwd_empty={not list(cwd.iterdir())}")


def _probe_copied_plugin_and_source(root):
    script = _script(root)
    cwd = _cwd(root, "copied usage it's cwd")
    base = (pathlib.Path(root) / "copied usage it's base").resolve()
    base.mkdir()
    cases, run = _make_run(base)
    proc = _cli(script, [], cwd)
    out = proc.stderr + proc.stdout
    cmds = _commands(out)
    quoted = (len(cmds) == 1
              and shlex.quote(str(script.resolve())) in cmds[0])
    executed = False
    run_cwd = _cwd(root, "copied usage run it's cwd")
    if len(cmds) == 1:
        run_proc = _run_printed(cmds[0], {PLACEHOLDER_CASES: str(cases),
                                          PLACEHOLDER_RUN: str(run)}, run_cwd)
        executed = (run_proc.returncode == 0
                    and (run / "grade-cases.json").is_file()
                    and not list(run_cwd.iterdir()))
    live = SCRIPT.read_text(encoding="utf-8")
    helper = ("class _AnchoredParser(argparse.ArgumentParser):" in live
              and "def _usage_remedy(raw_argv: list[str]," in live
              and PRODUCT_PARSER in live)
    legacy_absent = "parser = argparse.ArgumentParser(" not in live
    benign = _cli(script, ["--cases", str(cases), "--run-dir", str(run)], cwd)
    clean = (benign.returncode == 0 and "wrote " in benign.stdout
             and "`" not in benign.stdout + benign.stderr
             and not list(cwd.iterdir()))
    ok = (proc.returncode == 2 and quoted and executed and helper
          and legacy_absent and clean and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} quoted={quoted} executed={executed} "
                f"helper={helper} legacy_absent={legacy_absent} "
                f"clean={clean} cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _script(root)
    cwd = _cwd(root, "determinism usage it's cwd")
    project_a = (pathlib.Path(root) / "first usage it's root").resolve()
    project_b = (pathlib.Path(root) / "second usage it's root").resolve()
    project_a.mkdir()
    project_b.mkdir()
    first = _cli(script, [], cwd)
    second = _cli(script, [], cwd)
    other = _cli(script, ["--out", str(project_b / "out.json")], cwd)
    first_out = first.stderr + first.stdout
    second_out = second.stderr + second.stdout
    other_out = other.stderr + other.stdout
    cmds_a = _commands(first_out)
    cmds_b = _commands(other_out)
    expected_a = _expected(script, ["--cases", PLACEHOLDER_CASES,
                                    "--run-dir", PLACEHOLDER_RUN])
    expected_b = _expected(script, ["--out", str(project_b / "out.json"),
                                    "--cases", PLACEHOLDER_CASES,
                                    "--run-dir", PLACEHOLDER_RUN])
    tok_a = shlex.split(cmds_a[0]) if len(cmds_a) == 1 else []
    tok_b = shlex.split(cmds_b[0]) if len(cmds_b) == 1 else []
    isolated = (str(project_b / "out.json") in tok_b
                and str(project_b / "out.json") not in tok_a)
    ok = (first.returncode == second.returncode == other.returncode == 2
          and first_out == second_out and first_out != other_out
          and cmds_a == [expected_a] and cmds_b == [expected_b]
          and isolated and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first_out == second_out} "
                f"differs={first_out != other_out} "
                f"exact_a={cmds_a == [expected_a]} exact_b={cmds_b == [expected_b]} "
                f"isolated={isolated} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_no_arguments,
    _probe_missing_one,
    _probe_unknown_flag,
    _probe_dangling_and_equals,
    _probe_execute_and_malformed,
    _probe_copied_plugin_and_source,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e509-prepass-usage-"))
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
    print("prepass_cases_usage_remedy_quoting_root_anchoring_accuracy="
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
