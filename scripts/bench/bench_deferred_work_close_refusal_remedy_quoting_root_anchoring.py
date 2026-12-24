#!/usr/bin/env python3
"""bench_deferred_work_close_refusal_remedy_quoting_root_anchoring — do invalid --id/--date refusals quote runnable close commands?

    python3 scripts/bench/bench_deferred_work_close_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-497/raw/samples.jsonl
    python3 scripts/bench/bench_deferred_work_close_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. invalid --id and invalid --date refusals on spaced/apostrophe roots print exact quoted anchored deferred-work.py close commands preserving the DW-<n> and <YYYY-MM-DD> placeholders, existing resolution/decision/valid date, drop the bare error-only lines, and leave the caller cwd empty
  2. substituting placeholders and executing both printed commands from another spaced cwd closes the diagnosed DW entry and rewrites it canonically while leaving caller cwds empty
  3. a copied plugin at a spaced/apostrophe path quotes its own deferred-work.py path in both refusals and the printed close command runs from another spaced cwd
  4. clean check/add/close operations stay command-free while live source keeps _close_remedy with _rooted and drops the bare --id/--date error lines
  5. repeated invalid --id/--date refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own project root, and leave caller cwds empty

`--broken` restores the pre-fix bare `--id must be ...` and `--date must be ...`
lines without remedies.

The metric is `deferred_work_close_refusal_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "code-review" / "scripts" / "deferred-work.py"
LEDGER_REL = "docs/development/native/deferred-work.md"

THRESHOLD = (
    "deferred_work_close_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "invalid --id and invalid --date refusals on spaced/apostrophe roots print exact quoted anchored deferred-work.py close commands preserving the DW-<n> and <YYYY-MM-DD> placeholders, existing resolution/decision/valid date, drop the bare error-only lines, and leave the caller cwd empty",
    "substituting placeholders and executing both printed commands from another spaced cwd closes the diagnosed DW entry and rewrites it canonically while leaving caller cwds empty",
    "a copied plugin at a spaced/apostrophe path quotes its own deferred-work.py path in both refusals and the printed close command runs from another spaced cwd",
    "clean check/add/close operations stay command-free while live source keeps _close_remedy with _rooted and drops the bare --id/--date error lines",
    "repeated invalid --id/--date refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own project root, and leave caller cwds empty",
)

OPEN_LEDGER = """# Deferred Work

### DW-1: a finding
origin: code review of S-001, 2026-11-03
location: src/a.py:10
severity: high
reason: needs a follow-up
status: open
"""

PLACEHOLDER_ID = '"DW-<n>"'
PLACEHOLDER_DATE = '"<YYYY-MM-DD>"'
PLACEHOLDER_OUTCOME = '"<outcome>"'

_BROKEN = False
_CACHE: dict[tuple[str, bool], object] = {}


def _broken_source(source: str) -> str:
    replacements = (
        (
            'print(f"[ERROR] --id must be DW-<n> or <n>, got {args.id!r} — e.g. "\n'
            "                  f\"`{_close_remedy(root, args, id_token='\"DW-<n>\"')}`\",",
            'print(f"[ERROR] --id must be DW-<n> or <n>, got {args.id!r}",',
        ),
        (
            'print(f"[ERROR] --date must be YYYY-MM-DD, got {date!r} — e.g. "\n'
            "                  f\"`{_close_remedy(root, args, date_token='\"<YYYY-MM-DD>\"')}`\",",
            'print(f"[ERROR] --date must be YYYY-MM-DD, got {date!r}",',
        ),
    )
    for old, new in replacements:
        if old not in source:
            raise AssertionError("could not rewrite deferred-work.py for --broken")
        source = source.replace(old, new, 1)
    return source


def _load(script: pathlib.Path = SCRIPT):
    key = (str(script), _BROKEN)
    if key not in _CACHE:
        if _BROKEN:
            mod = type(sys)("deferred_work_e497_" + str(abs(hash(key))))
            mod.__file__ = str(script)
            source = _broken_source(script.read_text(encoding="utf-8"))
            exec(compile(source, str(script), "exec"), mod.__dict__)
        else:
            spec = importlib.util.spec_from_file_location(
                "deferred_work_e497_" + str(abs(hash(key))), script)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        _CACHE[key] = mod
    return _CACHE[key]


def _root(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _ledger(project: pathlib.Path, text: str = OPEN_LEDGER) -> pathlib.Path:
    path = project / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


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


def _line(err: str) -> str:
    stripped = err.strip()
    return stripped.splitlines()[-1] if stripped else ""


def _q(arg: str) -> str:
    text = str(arg)
    if re.fullmatch(r'"[^"\n]*"', text):
        return text
    return shlex.quote(text)


def _expected(script: pathlib.Path, project: pathlib.Path,
              entry_id: str, resolution: str, *,
              decision: str | None = None,
              date: str | None = None) -> str:
    tokens = ["--close", "--id", entry_id, "--resolution", resolution]
    if decision is not None:
        tokens += ["--decision", decision]
    if date is not None:
        tokens += ["--date", date]
    return " ".join([
        "python3", shlex.quote(str(script)),
        *[_q(t) for t in tokens],
        "--project-root", shlex.quote(str(pathlib.Path(project).resolve())),
    ])


def _run_printed(command: str, replacements: dict[str, str],
                 cwd: pathlib.Path) -> subprocess.CompletedProcess:
    filled = command
    for placeholder, value in replacements.items():
        filled = filled.replace(placeholder, shlex.quote(value), 1)
    tokens = shlex.split(filled)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(
        tokens, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120, stdin=subprocess.DEVNULL,
        cwd=str(cwd))


def _refusal_commands(mod, root, project: pathlib.Path, cwd: pathlib.Path,
                      script: pathlib.Path | None = None):
    _ledger(project)
    script = script or SCRIPT.resolve()
    id_argv = [
        "--close", "--project-root", str(project),
        "--id", "bad id", "--resolution", "fixed it's thing",
        "--decision", "accept it's choice", "--date", "2026-12-20",
    ]
    rc_id, _, err_id = _call_main(mod, id_argv, cwd)
    date_argv = [
        "--close", "--project-root", str(project),
        "--id", "DW-1", "--resolution", "fixed it's thing",
        "--decision", "accept it's choice", "--date", "20/12/2026",
    ]
    rc_date, _, err_date = _call_main(mod, date_argv, cwd)
    return (rc_id, err_id, rc_date, err_date,
            _expected(script, project, PLACEHOLDER_ID, "fixed it's thing",
                      decision="accept it's choice", date="2026-12-20"),
            _expected(script, project, "DW-1", "fixed it's thing",
                      decision="accept it's choice", date=PLACEHOLDER_DATE))


def _probe_exact(root):
    mod = _load()
    cwd = _root(root, "exact it's cwd")
    project = (pathlib.Path(root) / "first it's project").resolve()
    rc_id, err_id, rc_date, err_date, exp_id, exp_date = _refusal_commands(
        mod, root, project, cwd)
    line_id, line_date = _line(err_id), _line(err_date)
    cmds_id, cmds_date = _commands(line_id), _commands(line_date)
    ok = (rc_id == rc_date == 1
          and len(cmds_id) == 1 and cmds_id[0] == exp_id
          and len(cmds_date) == 1 and cmds_date[0] == exp_date
          and PLACEHOLDER_ID in line_id and PLACEHOLDER_DATE in line_date
          and "must be DW-<n> or <n>" in line_id
          and "must be YYYY-MM-DD" in line_date
          and not list(cwd.iterdir()))
    return ok, (f"rc=({rc_id},{rc_date}) id={cmds_id!r} date={cmds_date!r} "
                f"exp_id={exp_id!r} exp_date={exp_date!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute(root):
    mod = _load()
    cwd = _root(root, "exec it's cwd")
    run_cwd = _root(root, "other it's cwd")
    project = (pathlib.Path(root) / "exec it's project").resolve()
    rc_id, err_id, rc_date, err_date, _, _ = _refusal_commands(
        mod, root, project, cwd)
    cmds_id, cmds_date = _commands(_line(err_id)), _commands(_line(err_date))
    if len(cmds_id) != 1 or len(cmds_date) != 1:
        return False, f"id={cmds_id!r} date={cmds_date!r}"
    first = _run_printed(cmds_id[0], {PLACEHOLDER_ID: "DW-1"}, run_cwd)
    ledger = _ledger_path(project)
    after_first = ledger.read_text(encoding="utf-8")
    ledger.write_text(OPEN_LEDGER, encoding="utf-8")
    second = _run_printed(cmds_date[0], {PLACEHOLDER_DATE: "2026-12-21"}, run_cwd)
    after_second = ledger.read_text(encoding="utf-8")
    ok = (rc_id == rc_date == 1
          and first.returncode == 0 and second.returncode == 0
          and "status: done 2026-12-20" in after_first
          and "resolution: fixed it's thing" in after_first
          and "status: done 2026-12-21" in after_second
          and "resolution: fixed it's thing" in after_second
          and not list(run_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"first_rc={first.returncode} second_rc={second.returncode} "
                f"date20={'status: done 2026-12-20' in after_first} "
                f"date21={'status: done 2026-12-21' in after_second} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _ledger_path(project: pathlib.Path) -> pathlib.Path:
    return project / LEDGER_REL


def _probe_copied_plugin(root):
    cwd = _root(root, "copied it's cwd")
    run_cwd = _root(root, "copied run it's cwd")
    plugin = (pathlib.Path(root) / "it's my plugin").resolve()
    scripts = plugin / "skills" / "code-review" / "scripts"
    scripts.mkdir(parents=True)
    copied = scripts / "deferred-work.py"
    source = SCRIPT.read_text(encoding="utf-8")
    copied.write_text(
        _broken_source(source) if _BROKEN else source, encoding="utf-8")
    shutil.copytree(
        ROOT / "hooks" / "engine" / "modules",
        plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    mod = _load(copied)
    project = (pathlib.Path(root) / "copied it's project").resolve()
    rc_id, err_id, rc_date, err_date, exp_id, exp_date = _refusal_commands(
        mod, root, project, cwd, script=copied.resolve())
    cmds_id, cmds_date = _commands(_line(err_id)), _commands(_line(err_date))
    proc = None
    if len(cmds_id) == 1:
        proc = _run_printed(cmds_id[0], {PLACEHOLDER_ID: "1"}, run_cwd)
    ok = (rc_id == rc_date == 1
          and len(cmds_id) == 1 and cmds_id[0] == exp_id
          and len(cmds_date) == 1 and cmds_date[0] == exp_date
          and shlex.quote(str(copied)) in cmds_id[0]
          and proc is not None and proc.returncode == 0
          and "status: done 2026-12-20" in _ledger_path(project).read_text(encoding="utf-8")
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"rc=({rc_id},{rc_date}) id={cmds_id!r} date={cmds_date!r} "
                f"exp_id={exp_id!r} exp_date={exp_date!r} "
                f"run_rc={proc.returncode if proc else None}")


def _probe_benign_and_source(root):
    mod = _load()
    cwd = _root(root, "benign it's cwd")
    project = (pathlib.Path(root) / "benign it's project").resolve()
    _ledger(project)
    outputs = []
    outputs.append(_call_main(
        mod, ["--check", "--project-root", str(project)], cwd))
    outputs.append(_call_main(
        mod, ["--close", "--id", "DW-1", "--resolution", "closed it's fine",
              "--project-root", str(project)], cwd))
    outputs.append(_call_main(
        mod, ["--add", "--title", "it's new", "--origin", "review it's run",
              "--project-root", str(project)], cwd))
    benign = all(rc == 0 and "`" not in out and "`" not in err
                 and "python3" not in out and "python3" not in err
                 and "--project-root" not in out + err
                 for rc, out, err in outputs)
    benign = benign and not list(cwd.iterdir())
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = all(token not in source for token in (
        'print(f"[ERROR] --id must be DW-<n> or <n>, got {args.id!r}",',
        'print(f"[ERROR] --date must be YYYY-MM-DD, got {date!r}",'))
    helper = all(token in source for token in (
        "def _close_remedy(", "id_token: str | None = None",
        "date_token: str | None = None", "return _rooted(root, *tokens)",
        '--id must be DW-<n> or <n>, got {args.id!r} — e.g. ',
        '--date must be YYYY-MM-DD, got {date!r} — e.g. '))
    ok = benign and legacy_absent and helper
    return ok, (f"benign={benign} legacy_absent={legacy_absent} "
                f"helper={helper} rcs={[rc for rc, _, _ in outputs]}")


def _probe_two_roots_deterministic(root):
    mod = _load()
    cwd = _root(root, "determinism it's cwd")
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    rc1, err1, d1, derr1, exp_a, _ = _refusal_commands(
        mod, root, project_a, cwd)
    rc2, err2, d2, derr2, _, _ = _refusal_commands(
        mod, root, project_a, cwd)
    rc3, err3, d3, derr3, exp_b, _ = _refusal_commands(
        mod, root, project_b, cwd)
    cmd_a = _commands(_line(err1))
    cmd_b = _commands(_line(err3))
    tok_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tok_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    root_a, root_b = str(project_a), str(project_b)
    isolated = (root_a in tok_a and root_b not in tok_a
                and root_b in tok_b and root_a not in tok_b)
    ok = (rc1 == rc2 == rc3 == d1 == d2 == d3 == 1
          and err1 == err2 and derr1 == derr2 and err1 != err3
          and err1 + derr1 != err3 + derr3
          and len(cmd_a) == 1 and cmd_a[0] == exp_a
          and len(cmd_b) == 1 and cmd_b[0] == exp_b
          and isolated
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={err1 == err2 and derr1 == derr2} "
                f"differs={err1 != err3} isolated={isolated} "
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e497-dw-close-"))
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
    print("deferred_work_close_refusal_remedy_quoting_root_anchoring_accuracy="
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
