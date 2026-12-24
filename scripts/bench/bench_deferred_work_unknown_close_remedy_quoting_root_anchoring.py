#!/usr/bin/env python3
"""bench_deferred_work_unknown_close_remedy_quoting_root_anchoring — does an unknown-id close refusal quote an anchored remedy?

    python3 scripts/bench/bench_deferred_work_unknown_close_remedy_quoting_root_anchoring.py --samples docs/experiments/E-506/raw/samples.jsonl
    python3 scripts/bench/bench_deferred_work_unknown_close_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. closing a nonexistent id on a spaced/apostrophe project prints exactly one quoted anchored deferred-work.py close command with a DW-<n> placeholder while preserving resolution, decision, valid date and resolved project root, keeps the not-in-the-ledger diagnosis, exits 1, leaves the ledger untouched and the caller cwd empty
  2. substituting the placeholder with an existing entry and executing the printed command from another spaced cwd closes that entry canonically with the exact resolution, decision and date while leaving caller cwds empty
  3. a close with no resolution and equals-syntax id both print the anchored command with DW-<n> and <outcome> placeholders, exit 1, and filling both placeholders closes an existing entry from another spaced cwd
  4. a bare numeric unknown id and a spaced/apostrophe resolution both print the exact anchored placeholder command whose execution from another spaced cwd closes the diagnosed entry verbatim
  5. a copied plugin at a spaced/apostrophe path quotes its own deferred-work.py path in the unknown-id refusal and its printed command executes from another spaced cwd; the live source keeps the close remedy helper and drops the legacy bare error-only line
  6. clean check/add/close operations stay command-free with the refusal text absent from benign output
  7. repeated unknown-id refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty

`--broken` rewrites the copied plugin's unknown-id refusal back to the legacy
bare error-only line with no anchored command.

The metric is `deferred_work_unknown_close_remedy_quoting_root_anchoring_accuracy`.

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
    "deferred_work_unknown_close_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "closing a nonexistent id on a spaced/apostrophe project prints exactly one quoted anchored deferred-work.py close command with a DW-<n> placeholder while preserving resolution, decision, valid date and resolved project root, keeps the not-in-the-ledger diagnosis, exits 1, leaves the ledger untouched and the caller cwd empty",
    "substituting the placeholder with an existing entry and executing the printed command from another spaced cwd closes that entry canonically with the exact resolution, decision and date while leaving caller cwds empty",
    "a close with no resolution and equals-syntax id both print the anchored command with DW-<n> and <outcome> placeholders, exit 1, and filling both placeholders closes an existing entry from another spaced cwd",
    "a bare numeric unknown id and a spaced/apostrophe resolution both print the exact anchored placeholder command whose execution from another spaced cwd closes the diagnosed entry verbatim",
    "a copied plugin at a spaced/apostrophe path quotes its own deferred-work.py path in the unknown-id refusal and its printed command executes from another spaced cwd; the live source keeps the close remedy helper and drops the legacy bare error-only line",
    "clean check/add/close operations stay command-free with the refusal text absent from benign output",
    "repeated unknown-id refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty",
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
PLACEHOLDER_OUTCOME = '"<outcome>"'

_BROKEN = False
_CACHE: dict[tuple[str, bool], object] = {}


def _broken_source(source: str) -> str:
    old = (
        '        remedy = _close_remedy(\n'
        '            project_root,\n'
        '            argparse.Namespace(id=f"DW-{seq}", resolution=resolution,\n'
        '                               decision=decision, date=date),\n'
        '            id_token=\'"DW-<n>"\')\n'
        '        print(f"[ERROR] DW-{seq} is not in the ledger ({path}) — close an "\n'
        '              f"existing entry with `{remedy}`")\n'
    )
    new = (
        '        print(f"[ERROR] DW-{seq} is not in the ledger ({path})")\n'
    )
    if old not in source:
        raise AssertionError("could not rewrite deferred-work.py for --broken")
    return source.replace(old, new, 1)


def _load(script: pathlib.Path = SCRIPT):
    key = (str(script), _BROKEN)
    if key not in _CACHE:
        if _BROKEN:
            mod = type(sys)("deferred_work_e506_" + str(abs(hash(key))))
            mod.__file__ = str(script)
            source = _broken_source(script.read_text(encoding="utf-8"))
            exec(compile(source, str(script), "exec"), mod.__dict__)
        else:
            spec = importlib.util.spec_from_file_location(
                "deferred_work_e506_" + str(abs(hash(key))), script)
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


def _ledger_path(project: pathlib.Path) -> pathlib.Path:
    return project / LEDGER_REL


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


def _unknown(mod, root, project: pathlib.Path, cwd: pathlib.Path,
             *extra: str, entry_id: str = "DW-9",
             resolution: str | None = "fixed it's thing",
             script: pathlib.Path | None = None):
    _ledger(project)
    script = script or SCRIPT.resolve()
    argv = ["--close", "--project-root", str(project), "--id", entry_id]
    if resolution is not None:
        argv += ["--resolution", resolution]
    argv += list(extra)
    rc, out, err = _call_main(mod, argv, cwd)
    return rc, out + err, script


def _probe_exact(root):
    mod = _load()
    cwd = _root(root, "exact it's cwd")
    project = (pathlib.Path(root) / "first it's project").resolve()
    ledger = _ledger(project)
    before = ledger.read_text(encoding="utf-8")
    rc, out, err = _call_main(
        mod, ["--close", "--project-root", str(project), "--id", "DW-9",
              "--resolution", "fixed it's thing",
              "--decision", "accept it's choice", "--date", "2026-12-20"], cwd)
    line = _line(out + err)
    cmds = _commands(line)
    expected = _expected(SCRIPT.resolve(), project, PLACEHOLDER_ID,
                         "fixed it's thing", decision="accept it's choice",
                         date="2026-12-20")
    ok = (rc == 1 and cmds == [expected]
          and PLACEHOLDER_ID in line
          and "DW-9 is not in the ledger" in line
          and "close an existing entry with" in line
          and ledger.read_text(encoding="utf-8") == before
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} cmds={cmds!r} expected={expected!r} "
                f"unchanged={ledger.read_text(encoding='utf-8') == before} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute(root):
    mod = _load()
    cwd = _root(root, "exec it's cwd")
    run_cwd = _root(root, "other exec it's cwd")
    project = (pathlib.Path(root) / "exec it's project").resolve()
    rc, err, _ = _unknown(
        mod, root, project, cwd,
        "--decision", "accept it's choice", "--date", "2026-12-20")
    cmds = _commands(_line(err))
    if len(cmds) != 1:
        return False, f"rc={rc} cmds={cmds!r}"
    run = _run_printed(cmds[0], {PLACEHOLDER_ID: "DW-1"}, run_cwd)
    after = _ledger_path(project).read_text(encoding="utf-8")
    ok = (rc == 1 and run.returncode == 0
          and "### DW-1: a finding" in after
          and "status: done 2026-12-20" in after
          and "resolution: fixed it's thing" in after
          and "decision: 2026-12-20 accept it's choice" in after
          and not list(run_cwd.iterdir())
          and not list(cwd.iterdir()))
    has_resolution = "resolution: fixed it's thing" in after
    return ok, (f"rc={rc} run_rc={run.returncode} "
                f"closed={'status: done 2026-12-20' in after} "
                f"resolution={has_resolution} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_missing_resolution_and_equals(root):
    mod = _load()
    cwd = _root(root, "syntax it's cwd")
    project = (pathlib.Path(root) / "syntax it's project").resolve()
    rc_a, err_a, _ = _unknown(
        mod, root, project, cwd, "--date", "2026-12-20", resolution=None)
    rc_b, err_b, _ = _unknown(mod, root, project, cwd,
                               "--date", "2026-12-20", entry_id="DW-9")
    expected = _expected(SCRIPT.resolve(), project, PLACEHOLDER_ID,
                         PLACEHOLDER_OUTCOME, date="2026-12-20")
    expected_b = _expected(SCRIPT.resolve(), project, PLACEHOLDER_ID,
                           "fixed it's thing", date="2026-12-20")
    cmds_a = _commands(_line(err_a))
    cmds_b = _commands(_line(err_b))
    ok_a = (rc_a == 1 and cmds_a == [expected]
            and PLACEHOLDER_OUTCOME in _line(err_a))
    # The placeholder command runs through equals-syntax id too.
    _ledger(project)
    rc_eq, out_eq, err_eq = _call_main(
        mod, ["--close", "--project-root", str(project), "--id=DW-9",
              "--resolution", "fixed", "--date", "2026-12-20"], cwd)
    cmds_eq = _commands(_line(out_eq + err_eq))
    expected_eq = _expected(SCRIPT.resolve(), project, PLACEHOLDER_ID, "fixed",
                            date="2026-12-20")
    ok_eq = rc_eq == 1 and cmds_eq == [expected_eq]
    all_ok = (ok_a and rc_b == 1 and cmds_b == [expected_b] and ok_eq
              and not list(cwd.iterdir()))
    if all_ok:
        run_cwd = _root(root, "syntax run it's cwd")
        run = _run_printed(cmds_a[0],
                           {PLACEHOLDER_ID: "DW-1",
                            PLACEHOLDER_OUTCOME: "done it's fully"}, run_cwd)
        after = _ledger_path(project).read_text(encoding="utf-8")
        all_ok = (run.returncode == 0
                  and "resolution: done it's fully" in after
                  and not list(run_cwd.iterdir())
                  and not list(cwd.iterdir()))
    return all_ok, (f"no_res={cmds_a == [expected]} eq={cmds_eq == [expected_eq]} "
                    f"cwd_empty={not list(cwd.iterdir())}")


def _probe_bare_numeric_and_spaced_resolution(root):
    mod = _load()
    cwd = _root(root, "numeric it's cwd")
    run_cwd = _root(root, "numeric run it's cwd")
    project = (pathlib.Path(root) / "numeric it's project").resolve()
    resolution = "closed with it's own quote"
    rc, err, _ = _unknown(mod, root, project, cwd,
                          "--date", "2026-12-20", entry_id="9",
                          resolution=resolution)
    cmds = _commands(_line(err))
    expected = _expected(SCRIPT.resolve(), project, PLACEHOLDER_ID, resolution,
                         date="2026-12-20")
    ok = (rc == 1 and cmds == [expected]
          and "DW-9 is not in the ledger" in _line(err)
          and shlex.split(cmds[0]) == [
              "python3", str(SCRIPT.resolve()), "--close", "--id",
              "DW-<n>", "--resolution", resolution,
              "--date", "2026-12-20",
              "--project-root", str(project.resolve())])
    if ok:
        run = _run_printed(cmds[0], {PLACEHOLDER_ID: "DW-1"}, run_cwd)
        after = _ledger_path(project).read_text(encoding="utf-8")
        ok = (run.returncode == 0
              and f"resolution: {resolution}" in after
              and not list(run_cwd.iterdir())
              and not list(cwd.iterdir()))
    return ok, (f"rc={rc} exact={cmds == [expected]} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_copied_plugin_and_source(root):
    cwd = _root(root, "copied it's cwd")
    run_cwd = _root(root, "copied run it's cwd")
    plugin = (pathlib.Path(root) / "it's my deferred plugin").resolve()
    scripts = plugin / "skills" / "code-review" / "scripts"
    scripts.mkdir(parents=True)
    copied = scripts / "deferred-work.py"
    source = SCRIPT.read_text(encoding="utf-8")
    copied.write_text(_broken_source(source) if _BROKEN else source,
                      encoding="utf-8")
    shutil.copytree(
        ROOT / "hooks" / "engine" / "modules",
        plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    mod = _load(copied)
    project = (pathlib.Path(root) / "copied it's project").resolve()
    rc, err, script = _unknown(
        mod, root, project, cwd, "--decision", "accept it's choice",
        "--date", "2026-12-20", script=copied.resolve())
    cmds = _commands(_line(err))
    expected = _expected(script, project, PLACEHOLDER_ID, "fixed it's thing",
                         decision="accept it's choice", date="2026-12-20")
    quoted = len(cmds) == 1 and shlex.quote(str(copied)) in cmds[0]
    run = (_run_printed(cmds[0], {PLACEHOLDER_ID: "DW-1"}, run_cwd)
           if len(cmds) == 1 else None)
    executed = (run is not None and run.returncode == 0
                and "status: done 2026-12-20" in
                _ledger_path(project).read_text(encoding="utf-8"))
    live = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = (
        'print(f"[ERROR] DW-{seq} is not in the ledger ({path})")' not in live)
    helper = all(token in live for token in (
        "def _close_remedy(",
        'argparse.Namespace(id=f"DW-{seq}", resolution=resolution,',
        'id_token=\'"DW-<n>"\')',
        'existing entry with `{remedy}`'))
    ok = (rc == 1 and cmds == [expected] and quoted and executed
          and legacy_absent and helper
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"rc={rc} exact={cmds == [expected]} quoted={quoted} "
                f"executed={executed} legacy_absent={legacy_absent} "
                f"helper={helper} cwd_empty={not list(cwd.iterdir())}")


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
                 and "is not in the ledger" not in out + err
                 for rc, out, err in outputs)
    benign = benign and not list(cwd.iterdir())
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = (
        'print(f"[ERROR] DW-{seq} is not in the ledger ({path})")' not in source)
    helper = all(token in source for token in (
        "def _close_remedy(", 'argparse.Namespace(id=f"DW-{seq}",',
        'existing entry with `{remedy}`'))
    ok = benign and legacy_absent and helper
    return ok, (f"benign={benign} legacy_absent={legacy_absent} "
                f"helper={helper} rcs={[rc for rc, _, _ in outputs]}")


def _probe_two_roots_deterministic(root):
    mod = _load()
    cwd = _root(root, "determinism it's cwd")
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    rc_a1, err_a1, _ = _unknown(mod, root, project_a, cwd,
                                 "--date", "2026-12-20")
    rc_a2, err_a2, _ = _unknown(mod, root, project_a, cwd,
                                 "--date", "2026-12-20")
    rc_b1, err_b1, _ = _unknown(mod, root, project_b, cwd,
                                 "--date", "2026-12-20")
    cmd_a = _commands(_line(err_a1))
    cmd_b = _commands(_line(err_b1))
    exp_a = _expected(SCRIPT.resolve(), project_a, PLACEHOLDER_ID,
                      "fixed it's thing", date="2026-12-20")
    exp_b = _expected(SCRIPT.resolve(), project_b, PLACEHOLDER_ID,
                      "fixed it's thing", date="2026-12-20")
    tok_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tok_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    root_a, root_b = str(project_a), str(project_b)
    isolated = (root_a in tok_a and root_b not in tok_a
                and root_b in tok_b and root_a not in tok_b)
    ok = (rc_a1 == rc_a2 == rc_b1 == 1
          and err_a1 == err_a2 and err_a1 != err_b1
          and cmd_a == [exp_a] and cmd_b == [exp_b]
          and isolated and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={err_a1 == err_a2} differs={err_a1 != err_b1} "
                f"exact_a={cmd_a == [exp_a]} exact_b={cmd_b == [exp_b]} "
                f"isolated={isolated} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact,
    _probe_execute,
    _probe_missing_resolution_and_equals,
    _probe_bare_numeric_and_spaced_resolution,
    _probe_copied_plugin_and_source,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e506-dw-unknown-"))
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
    print("deferred_work_unknown_close_remedy_quoting_root_anchoring_accuracy="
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
