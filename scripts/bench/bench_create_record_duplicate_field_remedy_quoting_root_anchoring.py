#!/usr/bin/env python3
"""bench_create_record_duplicate_field_remedy_quoting_root_anchoring — does the record CLI quote anchored duplicate-field remedies?

    python3 scripts/bench/bench_create_record_duplicate_field_remedy_quoting_root_anchoring.py --samples docs/experiments/E-505/raw/samples.jsonl
    python3 scripts/bench/bench_create_record_duplicate_field_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a repeated --field Date on a spaced/apostrophe project prints the exact quoted anchored create-record.py command keeping the first value and dropping the duplicate, drops the legacy duplicate wording, exits 2, leaves no record and an empty caller cwd, and the printed command creates the record with the first date from another spaced cwd
  2. a convenience-flag conflict (--control with --field 'Control Command=...') prints the exact quoted anchored command preserving the convenience flag and sibling fields, drops the legacy duplicate wording, exits 2, and the printed command creates the record with the convenience value from another spaced cwd
  3. equals-syntax duplicate fields (--field=Date=...) and a non-gate IR record with a repeated --field Decision print exact quoted anchored commands keeping the first occurrence, exit 2, and each printed command creates the expected record from another spaced cwd
  4. two distinct conflicted labels in one invocation print anchored commands dropping every duplicate occurrence with both labels diagnosed; every printed command is runnable from another spaced cwd and produces the first value for each label, leaving caller cwds empty
  5. spaced/apostrophe title and value arguments are shell-quoted in the printed remedy and execute verbatim from another spaced cwd, preserving the exact title and field text in the created record
  6. a copied plugin at a spaced/apostrophe path quotes its own script path in the duplicate-field refusal and executes its printed command while the live source keeps the drop helper and drops the legacy duplicate wording; a clean generation and an existing-record refusal keep their expected behavior
  7. repeated duplicate-field refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty

`--broken` rewrites the copied plugin's duplicate-field block back to the
legacy bare message with no anchored command.

The metric is `create_record_duplicate_field_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "scripts" / "create-record.py"
ENGINE = ROOT / "hooks" / "engine" / "modules"

THRESHOLD = "create_record_duplicate_field_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "a repeated --field Date on a spaced/apostrophe project prints the exact quoted anchored create-record.py command keeping the first value and dropping the duplicate, drops the legacy duplicate wording, exits 2, leaves no record and an empty caller cwd, and the printed command creates the record with the first date from another spaced cwd",
    "a convenience-flag conflict (--control with --field 'Control Command=...') prints the exact quoted anchored command preserving the convenience flag and sibling fields, drops the legacy duplicate wording, exits 2, and the printed command creates the record with the convenience value from another spaced cwd",
    "equals-syntax duplicate fields (--field=Date=...) and a non-gate IR record with a repeated --field Decision print exact quoted anchored commands keeping the first occurrence, exit 2, and each printed command creates the expected record from another spaced cwd",
    "two distinct conflicted labels in one invocation print anchored commands dropping every duplicate occurrence with both labels diagnosed; every printed command is runnable from another spaced cwd and produces the first value for each label, leaving caller cwds empty",
    "spaced/apostrophe title and value arguments are shell-quoted in the printed remedy and execute verbatim from another spaced cwd, preserving the exact title and field text in the created record",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in the duplicate-field refusal and executes its printed command while the live source keeps the drop helper and drops the legacy duplicate wording; a clean generation and an existing-record refusal keep their expected behavior",
    "repeated duplicate-field refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty",
)

LEGACY_PHRASES = ("(--field and/or a convenience flag)",)
LEGACY_SOURCE = (
    '            print(f"ERROR: field \'{label}\' was supplied more than once "\n'
    '                  f"(--field and/or a convenience flag); a record carries one "\n'
    '                  f"value per field", file=sys.stderr)',
)
LEGACY_BLOCK = '''    if conflicts:
        for label in dict.fromkeys(conflicts):
            print(f"ERROR: field '{label}' was supplied more than once "
                  f"(--field and/or a convenience flag); a record carries one "
                  f"value per field", file=sys.stderr)
        return 2'''
PRODUCT_BLOCK = '''    if conflicts:
        drop = {index for indices in conflict_occurrences.values()
                for index in indices}
        command = self_command(root, _drop_field_args(sys.argv[1:], drop))
        for label in dict.fromkeys(conflicts):
            print(f"ERROR: field '{label}' was supplied more than once — "
                  f"a record carries one value per field; drop a duplicate "
                  f"with `{command}`", file=sys.stderr)
        return 2'''

_BROKEN = False


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _copy_plugin(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a record cli plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True)
    text = SCRIPT.read_text(encoding="utf-8")
    if _BROKEN:
        if PRODUCT_BLOCK not in text:
            raise AssertionError("duplicate-field block changed; update bench control")
        text = text.replace(PRODUCT_BLOCK, LEGACY_BLOCK, 1)
    (scripts / "create-record.py").write_text(text, encoding="utf-8")
    shutil.copytree(
        ENGINE, plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return plugin


def _script(root=None) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPT
    plugin = _copy_plugin(root)
    return plugin / "scripts" / "create-record.py"


def _experiment_caller(project: pathlib.Path, rid: str = "E-905",
                       title: str = "duplicate field") -> list[str]:
    return [
        "--project-root", str(project), "--kind", "experiment", "--id", rid,
        "--title", title, "--theory", "closed fixture",
        "--hypothesis", f'H-{rid.split("-")[-1]}: "x >= 0.90"',
        "--metrics", "x >= 0.90", "--design", "run the bench",
        "--scope", "src/**", "--lineage", "none",
        "--raw-samples", f"docs/experiments/{rid}/raw/samples.jsonl",
    ]


def _ir_caller(project: pathlib.Path, rid: str = "IR-905") -> list[str]:
    return [
        "--project-root", str(project), "--kind", "ir", "--id", rid,
        "--title", "readiness",
        "--field", "Research inputs=E-001",
        "--field", "Success criteria=runnable remedy",
        "--field", "Decision=READY",
        "--field", "Next step=sprint planning",
    ]


def _anchored(script: pathlib.Path, parts: list[str],
              root: pathlib.Path) -> str:
    return " ".join(
        ["python3", shlex.quote(str(script.resolve()))]
        + [shlex.quote(part) for part in parts]
        + ["--project-root", shlex.quote(str(root.resolve()))])


def _without_root(args: list[str]) -> list[str]:
    out: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--project-root":
            index += 2
            continue
        if token.startswith("--project-root="):
            index += 1
            continue
        out.append(token)
        index += 1
    return out


def _drop_field(args: list[str], occurrences: set[int]) -> list[str]:
    out: list[str] = []
    seen = 0
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--field" and index + 1 < len(args):
            if seen not in occurrences:
                out += [token, args[index + 1]]
            seen += 1
            index += 2
            continue
        if token.startswith("--field="):
            if seen not in occurrences:
                out.append(token)
            seen += 1
            index += 1
            continue
        out.append(token)
        index += 1
    return out


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run_printed(command: str, cwd: pathlib.Path):
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*create-record\.py [^`\n]+?)`", text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_PHRASES if phrase in text]


def _probe_repeated_field_date(root):
    script = _script(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "repeated field cwd")
    caller = _experiment_caller(project) + [
        "--field", "Date=2020-01-02", "--field", "Date=2020-01-03"]
    expected = _anchored(
        script, _without_root(_drop_field(caller, {1})), project)
    proc = _cli(script, caller, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    record = project / "docs" / "experiments" / "E-905.md"
    ok = (proc.returncode == 2 and cmds == [expected]
          and "field 'Date' was supplied more than once" in out
          and not _legacy(out) and "traceback" not in out.lower()
          and not record.exists() and not list(cwd.iterdir()))
    if ok:
        call_cwd = _cwd(root, "repeated field call cwd")
        run = _run_printed(cmds[0], call_cwd)
        text = record.read_text(encoding="utf-8") if record.is_file() else ""
        ok = (run.returncode == 0
              and "- **Date:** 2020-01-02" in text
              and "2020-01-03" not in text
              and not list(call_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"record={record.is_file()} cwd_empty={not list(cwd.iterdir())}")


def _probe_convenience_flag_conflict(root):
    script = _script(root)
    project = (pathlib.Path(root) / "control it's project").resolve()
    cwd = _cwd(root, "convenience cwd")
    caller = _experiment_caller(project, rid="E-906") + [
        "--control", "echo first control",
        "--field", "Control Command=echo second control"]
    expected = _anchored(
        script, _without_root(_drop_field(caller, {0})), project)
    proc = _cli(script, caller, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    record = project / "docs" / "experiments" / "E-906.md"
    ok = (proc.returncode == 2 and cmds == [expected]
          and "field 'Control Command' was supplied more than once" in out
          and not _legacy(out) and not record.exists()
          and not list(cwd.iterdir()))
    if ok:
        call_cwd = _cwd(root, "convenience call cwd")
        run = _run_printed(cmds[0], call_cwd)
        text = record.read_text(encoding="utf-8") if record.is_file() else ""
        ok = (run.returncode == 0
              and "- **Control Command:** echo first control" in text
              and "echo second control" not in text
              and not list(call_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"record={record.is_file()} cwd_empty={not list(cwd.iterdir())}")


def _probe_equals_syntax_and_ir_kind(root):
    script = _script(root)
    cwd = _cwd(root, "equals ir cwd")
    details = []
    all_ok = True
    project_eq = (pathlib.Path(root) / "equals it's project").resolve()
    caller_eq = _experiment_caller(project_eq, rid="E-907") + [
        "--field=Date=2020-02-02", "--field=Date=2020-02-03"]
    expected_eq = _anchored(
        script, _without_root(_drop_field(caller_eq, {1})), project_eq)
    proc_eq = _cli(script, caller_eq, cwd)
    out_eq = proc_eq.stdout + proc_eq.stderr
    cmds_eq = _commands(out_eq)
    ok_eq = (proc_eq.returncode == 2 and cmds_eq == [expected_eq]
             and not _legacy(out_eq) and not list(cwd.iterdir()))
    if ok_eq:
        call_cwd = _cwd(root, "equals call cwd")
        run = _run_printed(cmds_eq[0], call_cwd)
        text = (project_eq / "docs" / "experiments" / "E-907.md").read_text(
            encoding="utf-8")
        ok_eq = (run.returncode == 0 and "- **Date:** 2020-02-02" in text
                 and "2020-02-03" not in text
                 and not list(call_cwd.iterdir()))
    all_ok = all_ok and ok_eq
    details.append(f"equals:rc={proc_eq.returncode} exact={cmds_eq == [expected_eq]}")

    project_ir = (pathlib.Path(root) / "ir it's project").resolve()
    caller_ir = _ir_caller(project_ir) + ["--field", "Decision=NOT-READY"]
    # Decision duplicates the third field occurrence (index 2 kept, index 4 dropped).
    expected_ir = _anchored(
        script, _without_root(_drop_field(caller_ir, {4})), project_ir)
    proc_ir = _cli(script, caller_ir, cwd)
    out_ir = proc_ir.stdout + proc_ir.stderr
    cmds_ir = _commands(out_ir)
    ok_ir = (proc_ir.returncode == 2 and cmds_ir == [expected_ir]
             and "field 'Decision' was supplied more than once" in out_ir
             and not _legacy(out_ir) and not list(cwd.iterdir()))
    if ok_ir:
        call_cwd = _cwd(root, "ir call cwd")
        run = _run_printed(cmds_ir[0], call_cwd)
        record = project_ir / "docs" / "development" / "IR-905.md"
        text = record.read_text(encoding="utf-8") if record.is_file() else ""
        ok_ir = (run.returncode == 0 and "- **Decision:** READY" in text
                 and "- **Decision:** NOT-READY" not in text
                 and not list(call_cwd.iterdir()))
    all_ok = all_ok and ok_ir
    details.append(f"ir:rc={proc_ir.returncode} exact={cmds_ir == [expected_ir]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_multiple_conflicts(root):
    script = _script(root)
    project = (pathlib.Path(root) / "multi it's project").resolve()
    cwd = _cwd(root, "multi cwd")
    caller = _experiment_caller(project, rid="E-908") + [
        "--field", "Date=2020-03-02", "--field", "Date=2020-03-03",
        "--field", "Control Command=first control",
        "--field", "Control Command=second control",
    ]
    expected = _anchored(
        script, _without_root(_drop_field(caller, {1, 3})), project)
    proc = _cli(script, caller, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    record = project / "docs" / "experiments" / "E-908.md"
    ok = (proc.returncode == 2 and len(cmds) == 2
          and all(cmd == expected for cmd in cmds)
          and "field 'Date' was supplied more than once" in out
          and "field 'Control Command' was supplied more than once" in out
          and not _legacy(out) and not record.exists()
          and not list(cwd.iterdir()))
    if ok:
        call_cwd = _cwd(root, "multi call cwd")
        run = _run_printed(cmds[0], call_cwd)
        text = record.read_text(encoding="utf-8") if record.is_file() else ""
        ok = (run.returncode == 0
              and "- **Date:** 2020-03-02" in text
              and "2020-03-03" not in text
              and "- **Control Command:** first control" in text
              and "second control" not in text
              and not list(call_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={len(cmds)} "
                f"all_exact={bool(cmds) and all(c == expected for c in cmds)} "
                f"record={record.is_file()} cwd_empty={not list(cwd.iterdir())}")


def _probe_spaced_arguments(root):
    script = _script(root)
    project = (pathlib.Path(root) / "spaced args it's project").resolve()
    cwd = _cwd(root, "spaced args cwd")
    title = "it's a spaced title"
    caller = _experiment_caller(project, rid="E-909", title=title) + [
        "--control", "echo 'a spaced control'",
        "--field", "Date=2020-04-02",
        "--field", "Date=2020-04-03",
        "--field", "Control Command=other control",
    ]
    # Field occurrences: Date=2020-04-02 (0), Date=2020-04-03 (1, drop),
    # Control Command=other control (2, drop, conflicts with --control).
    expected = _anchored(
        script, _without_root(_drop_field(caller, {1, 2})), project)
    proc = _cli(script, caller, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    ok = (proc.returncode == 2 and len(cmds) == 2
          and all(cmd == expected for cmd in cmds)
          and shlex.split(cmds[0]) == [
              "python3", str(script.resolve()), *_without_root(
                  _drop_field(caller, {1, 2})),
              "--project-root", str(project.resolve())]
          and not _legacy(out) and not list(cwd.iterdir()))
    record = project / "docs" / "experiments" / "E-909.md"
    if ok:
        call_cwd = _cwd(root, "spaced args call cwd")
        run = _run_printed(cmds[0], call_cwd)
        text = record.read_text(encoding="utf-8") if record.is_file() else ""
        ok = (run.returncode == 0
              and f"## Experiment: E-909 — {title}" in text
              and "- **Control Command:** echo 'a spaced control'" in text
              and "other control" not in text
              and not list(call_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={len(cmds)} "
                f"exact={bool(cmds) and all(c == expected for c in cmds)} "
                f"record={record.is_file()} cwd_empty={not list(cwd.iterdir())}")


def _probe_copied_plugin_and_source(root):
    script = _script(root)
    cwd = _cwd(root, "copied cwd")
    project = (pathlib.Path(root) / "copied it's project").resolve()
    caller = _experiment_caller(project, rid="E-910") + [
        "--field", "Date=2020-05-02", "--field", "Date=2020-05-03"]
    proc = _cli(script, caller, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    script_path = str(script.resolve())
    quoted = len(cmds) == 1 and script_path in shlex.split(cmds[0])
    call_cwd = _cwd(root, "copied call cwd")
    run = _run_printed(cmds[0], call_cwd) if len(cmds) == 1 else None
    record = project / "docs" / "experiments" / "E-910.md"
    executed = (run is not None and run.returncode == 0 and record.is_file()
                and "- **Date:** 2020-05-02" in record.read_text(encoding="utf-8"))
    clean_project = (pathlib.Path(root) / "clean it's project").resolve()
    clean = _cli(script, _experiment_caller(clean_project, rid="E-911"), cwd)
    clean_out = clean.stdout + clean.stderr
    clean_ok = (clean.returncode == 0
                and (clean_project / "docs" / "experiments" / "E-911.md").is_file()
                and "ERROR:" not in clean_out and not _legacy(clean_out))
    existing = _cli(script, _experiment_caller(clean_project, rid="E-911"), cwd)
    existing_out = existing.stdout + existing.stderr
    existing_cmds = _commands(existing_out)
    existing_ok = (existing.returncode == 2 and "already exists" in existing_out
                   and len(existing_cmds) == 1
                   and "--force" in shlex.split(existing_cmds[0]))
    live = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = not any(literal in live for literal in LEGACY_SOURCE)
    helper = ("def _drop_field_args(" in live
              and "conflict_occurrences" in live)
    ok = (proc.returncode == 2 and quoted and executed and clean_ok
          and existing_ok and legacy_absent and helper
          and not list(call_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"quoted={quoted} executed={executed} clean={clean_ok} "
                f"existing={existing_ok} legacy_absent={legacy_absent} "
                f"helper={helper} cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _script(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    args_a = _experiment_caller(project_a, rid="E-912") + [
        "--field", "Date=2020-06-02", "--field", "Date=2020-06-03"]
    args_b = _experiment_caller(project_b, rid="E-912") + [
        "--field", "Date=2020-06-02", "--field", "Date=2020-06-03"]
    first = _cli(script, args_a, cwd)
    second = _cli(script, args_a, cwd)
    third = _cli(script, args_b, cwd)
    first_out = first.stdout + first.stderr
    second_out = second.stdout + second.stderr
    third_out = third.stdout + third.stderr
    cmds_a = _commands(first_out)
    cmds_b = _commands(third_out)
    tokens_a = shlex.split(cmds_a[0]) if len(cmds_a) == 1 else []
    tokens_b = shlex.split(cmds_b[0]) if len(cmds_b) == 1 else []
    script_path = str(script.resolve())
    root_a = str(project_a.resolve())
    root_b = str(project_b.resolve())
    isolated = (script_path in tokens_a and script_path in tokens_b
                and root_a in tokens_a and root_b in tokens_b
                and root_a not in tokens_b and root_b not in tokens_a)
    ok = (first.returncode == second.returncode == third.returncode == 2
          and first_out == second_out and first_out != third_out
          and isolated and not list(cwd.iterdir()))
    return ok, (f"equal={first_out == second_out} differs={first_out != third_out} "
                f"isolated={isolated} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_repeated_field_date,
    _probe_convenience_flag_conflict,
    _probe_equals_syntax_and_ir_kind,
    _probe_multiple_conflicts,
    _probe_spaced_arguments,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e505-record-dupfield-"))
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
    print("create_record_duplicate_field_remedy_quoting_root_anchoring_accuracy="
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
