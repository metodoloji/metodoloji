#!/usr/bin/env python3
"""bench_deferred_work_usage_remedy_quoting_root_anchoring — does deferred-work quote anchored usage remedies?

    python3 scripts/bench/bench_deferred_work_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-510/raw/samples.jsonl
    python3 scripts/bench/bench_deferred_work_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. no action prints the exact quoted anchored check command with a project-root placeholder, keeps the required-action diagnosis, drops the legacy usage block, exits 2, and leaves the caller cwd empty
  2. conflicting actions keep the first supplied action and its options while dropping later actions, quote exact anchored commands with placeholders or the resolved root, keep the mutual-exclusion diagnosis, drop legacy usage, exit 2 and leave caller cwds empty
  3. invalid and blank --severity values replace the value with a severity placeholder preserving sibling add options, an extra flag is dropped while keeping supplied options, and the choice/unrecognized diagnoses remain with legacy usage gone and caller cwds empty
  4. dangling value flags across title, origin, reason, id, date and resolution print exact anchored commands with quoted placeholders preserving siblings; equals-syntax inputs preserve values while filling missing placeholders; legacy usage is gone and caller cwds stay empty
  5. filling placeholders and executing printed check, add and close commands from another spaced cwd lists, appends and closes ledger entries while leaving caller cwds empty and entry content intact
  6. a copied plugin at a spaced/apostrophe path quotes its own script path in the no-action refusal and executes its filled check command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, and benign check output stays command-free
  7. repeated no-action refusals against two spaced/apostrophe roots are byte-identical per root, anchor each command at its own root, isolate roots, and leave caller cwds empty

`--broken` rewrites the copied plugin's top-level parser back to plain
argparse.ArgumentParser, restoring the legacy bare usage block.

The metric is `deferred_work_usage_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "code-review" / "scripts" / "deferred-work.py"
MODULES = ROOT / "hooks" / "engine" / "modules"
SKELETON = ROOT / "hooks" / "scripts" / "skeleton.py"
TEMPLATES = ROOT / "templates"

THRESHOLD = "deferred_work_usage_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "no action prints the exact quoted anchored check command with a project-root placeholder, keeps the required-action diagnosis, drops the legacy usage block, exits 2, and leaves the caller cwd empty",
    "conflicting actions keep the first supplied action and its options while dropping later actions, quote exact anchored commands with placeholders or the resolved root, keep the mutual-exclusion diagnosis, drop legacy usage, exit 2 and leave caller cwds empty",
    "invalid and blank --severity values replace the value with a severity placeholder preserving sibling add options, an extra flag is dropped while keeping supplied options, and the choice/unrecognized diagnoses remain with legacy usage gone and caller cwds empty",
    "dangling value flags across title, origin, reason, id, date and resolution print exact anchored commands with quoted placeholders preserving siblings; equals-syntax inputs preserve values while filling missing placeholders; legacy usage is gone and caller cwds stay empty",
    "filling placeholders and executing printed check, add and close commands from another spaced cwd lists, appends and closes ledger entries while leaving caller cwds empty and entry content intact",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in the no-action refusal and executes its filled check command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, and benign check output stays command-free",
    "repeated no-action refusals against two spaced/apostrophe roots are byte-identical per root, anchor each command at its own root, isolate roots, and leave caller cwds empty",
)

LEGACY_USAGE = ("usage: deferred-work.py",)
PLACEHOLDER_ROOT = '"<project-root>"'
PLACEHOLDER_TITLE = '"<title>"'
PLACEHOLDER_ORIGIN = '"<origin>"'
PLACEHOLDER_REASON = '"<reason>"'
PLACEHOLDER_ID = '"DW-<n>"'
PLACEHOLDER_RESOLUTION = '"<outcome>"'
PLACEHOLDER_DATE = '"<YYYY-MM-DD>"'
PLACEHOLDER_SEVERITY = '"<severity>"'

LEGACY_PARSER = "    ap = argparse.ArgumentParser("
PRODUCT_PARSER = "    ap = _AnchoredParser("

LEDGER = """# Deferred work

### DW-1: first finding
origin: review, 2026-11-01
location: src/a.py:1
severity: high
reason: later
status: open
"""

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


def _project(root, name: str, ledger: str = LEDGER) -> pathlib.Path:
    project = (pathlib.Path(root) / name).resolve()
    target = project / "docs" / "development" / "native" / "deferred-work.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(ledger, encoding="utf-8")
    return project


def _broken_script(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a deferred plugin").resolve()
    scripts = plugin / "skills" / "code-review" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    if PRODUCT_PARSER not in text:
        raise AssertionError("deferred-work parser changed; update the bench control")
    text = text.replace(PRODUCT_PARSER, LEGACY_PARSER, 1)
    (scripts / "deferred-work.py").write_text(text, encoding="utf-8")
    shutil.copytree(MODULES, plugin / "hooks" / "engine" / "modules",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (plugin / "hooks" / "scripts").mkdir(parents=True, exist_ok=True)
    shutil.copy2(SKELETON, plugin / "hooks" / "scripts" / "skeleton.py")
    shutil.copytree(TEMPLATES, plugin / "templates",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return scripts / "deferred-work.py"


def _script(root=None) -> pathlib.Path:
    return _broken_script(root) if _BROKEN else SCRIPT


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _quote_arg(arg: str) -> str:
    if re.fullmatch(r'"[^"\n]*"', arg):
        return arg
    return shlex.quote(arg)


def _expected(script: pathlib.Path, parts: list[str]) -> str:
    return " ".join(
        ["python3", shlex.quote(str(script.resolve()))]
        + [_quote_arg(part) for part in parts])


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*deferred-work\.py[^`\n]*)`", text)]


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


def _probe_no_action(root):
    script = _script(root)
    cwd = _cwd(root, "no action it's cwd")
    proc = _cli(script, [], cwd)
    out = proc.stderr + proc.stdout
    cmds = _commands(out)
    expected = _expected(script, ["--check", "--project-root",
                                  PLACEHOLDER_ROOT])
    ok = (proc.returncode == 2 and cmds == [expected]
          and "one of the arguments --check --migrate --add --close is required" in out
          and not _legacy(out) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"legacy={_legacy(out)!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_conflicting_actions(root):
    script = _script(root)
    cwd = _cwd(root, "conflict it's cwd")
    project = _project(root, "conflict it's project")
    cases = (
        (["--check", "--add", "--title", "T", "--origin", "O"],
         ["--check", "--project-root", PLACEHOLDER_ROOT], PLACEHOLDER_ROOT,
         "argument --add: not allowed with argument --check"),
        (["--add", "--title", "T", "--origin", "O", "--close"],
         ["--add", "--title", "T", "--origin", "O", "--project-root",
          PLACEHOLDER_ROOT], PLACEHOLDER_ROOT,
         "argument --close: not allowed with argument --add"),
        (["--close", "--project-root", str(project), "--check"],
         ["--close", "--id", PLACEHOLDER_ID, "--resolution",
          PLACEHOLDER_RESOLUTION, "--project-root", str(project)],
         str(project),
         "argument --check: not allowed with argument --close"),
    )
    details = []
    all_ok = True
    for args, parts, root_text, marker in cases:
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


def _probe_invalid_severity_and_unknown(root):
    script = _script(root)
    cwd = _cwd(root, "severity it's cwd")
    project = _project(root, "severity it's project")
    cases = (
        (["--add", "--title", "T it's", "--origin", "O it's",
          "--severity", "bogus", "--project-root", str(project)],
         ["--add", "--title", "T it's", "--origin", "O it's",
          "--severity", PLACEHOLDER_SEVERITY, "--project-root", str(project)],
         "invalid choice"),
        (["--add", "--title", "T", "--origin", "O", "--severity=",
          "--project-root", str(project)],
         ["--add", "--title", "T", "--origin", "O",
          "--severity", PLACEHOLDER_SEVERITY, "--project-root", str(project)],
         "invalid choice"),
        (["--add", "--title", "T", "--origin", "O", "--nope", "--json",
          "--project-root", str(project)],
         ["--add", "--title", "T", "--origin", "O", "--json",
          "--project-root", str(project)],
         "unrecognized arguments: --nope"),
    )
    details = []
    all_ok = True
    for args, parts, marker in cases:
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


def _probe_dangling_and_equals(root):
    script = _script(root)
    cwd = _cwd(root, "dangling it's cwd")
    project = _project(root, "dangling it's project")
    cases = (
        (["--add", "--title"],
         ["--add", "--title", PLACEHOLDER_TITLE, "--origin", PLACEHOLDER_ORIGIN,
          "--project-root", PLACEHOLDER_ROOT], "expected one argument"),
        (["--add", "--title", "T", "--origin"],
         ["--add", "--title", "T", "--origin", PLACEHOLDER_ORIGIN,
          "--project-root", PLACEHOLDER_ROOT], "expected one argument"),
        (["--close", "--id", "--project-root", str(project)],
         ["--close", "--id", PLACEHOLDER_ID, "--resolution",
          PLACEHOLDER_RESOLUTION, "--project-root", str(project)],
         "expected one argument"),
        (["--close", "--id", "DW-1", "--resolution", "--date", "2026-12-24"],
         ["--close", "--id", "DW-1", "--resolution", PLACEHOLDER_RESOLUTION,
          "--date", "2026-12-24", "--project-root", PLACEHOLDER_ROOT],
         "expected one argument"),
        (["--add", "--title=T it's", "--origin=O it's",
          "--severity=bogus", f"--project-root={project}"],
         ["--add", "--title", "T it's", "--origin", "O it's",
          "--severity", PLACEHOLDER_SEVERITY, "--project-root", str(project)],
         "invalid choice"),
    )
    details = []
    all_ok = True
    for args, parts, marker in cases:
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


def _probe_execute_printed(root):
    script = _script(root)
    cwd = _cwd(root, "execute it's cwd")
    project = _project(root, "execute it's project")
    proc_check = _cli(script, [], cwd)
    check_cmds = _commands(proc_check.stderr + proc_check.stdout)
    check_expected = _expected(script, ["--check", "--project-root",
                                        PLACEHOLDER_ROOT])
    ok_check_exact = proc_check.returncode == 2 and check_cmds == [check_expected]
    ok_check_run = False
    if ok_check_exact:
        run_cwd = _cwd(root, "execute check it's cwd")
        run = _run_printed(check_cmds[0], {
            "<project-root>": str(project)}, run_cwd)
        ok_check_run = (run.returncode == 0
                        and "entries  : 1 total" in run.stdout + run.stderr
                        and not list(run_cwd.iterdir()))
    ok_check = ok_check_exact and ok_check_run

    proc_add = _cli(script, ["--add", "--title"], cwd)
    add_cmds = _commands(proc_add.stderr + proc_add.stdout)
    add_expected = _expected(
        script, ["--add", "--title", PLACEHOLDER_TITLE, "--origin",
                 PLACEHOLDER_ORIGIN, "--project-root", PLACEHOLDER_ROOT])
    ok_add_exact = proc_add.returncode == 2 and add_cmds == [add_expected]
    ok_add_run = False
    if ok_add_exact:
        run_cwd = _cwd(root, "execute add it's cwd")
        run = _run_printed(add_cmds[0], {
            "<title>": "second finding",
            "<origin>": "review, 2026-12-24",
            "<project-root>": str(project)}, run_cwd)
        ledger = (project / "docs" / "development" / "native"
                  / "deferred-work.md").read_text(encoding="utf-8")
        ok_add_run = (run.returncode == 0 and "### DW-2:" in ledger
                      and "second finding" in ledger
                      and not list(run_cwd.iterdir()))

    proc_close = _cli(script, ["--close", "--id"], cwd)
    close_cmds = _commands(proc_close.stderr + proc_close.stdout)
    close_expected = _expected(
        script, ["--close", "--id", PLACEHOLDER_ID, "--resolution",
                 PLACEHOLDER_RESOLUTION, "--project-root",
                 PLACEHOLDER_ROOT])
    ok_close_exact = proc_close.returncode == 2 and close_cmds == [close_expected]
    ok_close_run = False
    ok_intact = False
    if ok_close_exact:
        run_cwd = _cwd(root, "execute close it's cwd")
        run = _run_printed(close_cmds[0], {
            "DW-<n>": "DW-2", "<outcome>": "fixed it",
            "<project-root>": str(project)}, run_cwd)
        ledger = (project / "docs" / "development" / "native"
                  / "deferred-work.md").read_text(encoding="utf-8")
        ok_close_run = (run.returncode == 0 and "status: done" in ledger
                        and "resolution: fixed it" in ledger
                        and not list(run_cwd.iterdir()))
        ok_intact = "### DW-1:" in ledger and "first finding" in ledger
    ok = (ok_check and ok_add_exact and ok_add_run and ok_close_exact
          and ok_close_run and ok_intact and not list(cwd.iterdir()))
    return ok, (f"check={ok_check} add_exact={ok_add_exact} add_run={ok_add_run} "
                f"close_exact={ok_close_exact} close_run={ok_close_run} "
                f"intact={ok_intact} cwd_empty={not list(cwd.iterdir())}")


def _probe_copied_plugin_and_source(root):
    script = _script(root)
    cwd = _cwd(root, "copied usage it's cwd")
    project = _project(root, "copied usage it's project")
    proc = _cli(script, [], cwd)
    out = proc.stderr + proc.stdout
    cmds = _commands(out)
    quoted = (len(cmds) == 1
              and shlex.quote(str(script.resolve())) in cmds[0])
    executed = False
    run_cwd = _cwd(root, "copied usage run it's cwd")
    if len(cmds) == 1:
        run = _run_printed(cmds[0], {"<project-root>": str(project)}, run_cwd)
        executed = (run.returncode == 0
                    and "entries  : 1 total" in run.stdout + run.stderr
                    and not list(run_cwd.iterdir()))
    live = SCRIPT.read_text(encoding="utf-8")
    helper = ("class _AnchoredParser(argparse.ArgumentParser):" in live
              and "def _usage_remedy(raw_argv: list[str]) -> str:" in live
              and PRODUCT_PARSER in live)
    legacy_absent = LEGACY_PARSER not in live
    benign = _cli(script, ["--check", "--project-root", str(project)], cwd)
    clean = (benign.returncode == 0
             and "`" not in benign.stdout + benign.stderr
             and not _commands(benign.stdout + benign.stderr)
             and not list(cwd.iterdir()))
    ok = (proc.returncode == 2 and quoted and executed and helper
          and legacy_absent and clean and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} quoted={quoted} executed={executed} "
                f"helper={helper} legacy_absent={legacy_absent} "
                f"clean={clean} cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _script(root)
    cwd = _cwd(root, "determinism usage it's cwd")
    project_a = _project(root, "first usage it's project")
    project_b = _project(root, "second usage it's project")
    args_a = ["--project-root", str(project_a)]
    args_b = ["--project-root", str(project_b)]
    a1 = _cli(script, args_a, cwd)
    a2 = _cli(script, args_a, cwd)
    b1 = _cli(script, args_b, cwd)
    out_a1 = a1.stderr + a1.stdout
    out_a2 = a2.stderr + a2.stdout
    out_b1 = b1.stderr + b1.stdout
    cmd_a = _commands(out_a1)
    cmd_b = _commands(out_b1)
    exp_a = _expected(script, ["--check", "--project-root", str(project_a)])
    exp_b = _expected(script, ["--check", "--project-root", str(project_b)])
    tok_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tok_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    isolated = (str(project_a) in tok_a and str(project_b) not in tok_a
                and str(project_b) in tok_b and str(project_a) not in tok_b)
    ok = (a1.returncode == a2.returncode == b1.returncode == 2
          and out_a1 == out_a2 and out_a1 != out_b1
          and cmd_a == [exp_a] and cmd_b == [exp_b]
          and isolated and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={out_a1 == out_a2} differs={out_a1 != out_b1} "
                f"exact_a={cmd_a == [exp_a]} exact_b={cmd_b == [exp_b]} "
                f"isolated={isolated} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_no_action,
    _probe_conflicting_actions,
    _probe_invalid_severity_and_unknown,
    _probe_dangling_and_equals,
    _probe_execute_printed,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e510-deferred-usage-"))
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
    print("deferred_work_usage_remedy_quoting_root_anchoring_accuracy="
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
