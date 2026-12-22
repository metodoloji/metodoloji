#!/usr/bin/env python3
"""bench_deferred_work_cli_remedy_root_anchoring — do deferred-work CLI remedies run from another cwd?

    python3 scripts/bench/bench_deferred_work_cli_remedy_root_anchoring.py --samples docs/experiments/E-450/raw/samples.jsonl
    python3 scripts/bench/bench_deferred_work_cli_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. --check's legacy warning names an anchored rooted migrate command that migrates the ledger from another cwd
  2. --check --json carries the same anchored rooted command in its machine-readable warnings
  3. --migrate's dry-run hint names an anchored rooted apply command that writes from another cwd
  4. --migrate --write with residual problems names an anchored rooted check command that runs from another cwd
  5. --add and --close on a missing ledger name an anchored rooted skeleton install that creates the ledger from another cwd
  6. --close refusals name anchored rooted close/add commands naming the entry, and the close command closes from another cwd
  7. --add's missing-field refusal names an anchored rooted add example; no bare legacy flags remain and clean successes stay command-free
  8. preserved invariants: --check/--add/--close semantics hold, repeated calls are deterministic, and the caller cwd stays empty

`--broken` monkeypatches the module's `_rooted` and `_skeleton_install`
helpers to return the pre-fix bare option spellings, restoring the
non-runnable remedies.

The metric is `deferred_work_cli_remedy_root_anchoring_accuracy`.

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
SKELETON = ROOT / "hooks" / "scripts" / "skeleton.py"
LEDGER_REL = "docs/development/native/deferred-work.md"

THRESHOLD = "deferred_work_cli_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "check's legacy warning names an anchored rooted migrate command that migrates the ledger from another cwd",
    "check --json carries the same anchored rooted command in its machine-readable warnings",
    "migrate's dry-run hint names an anchored rooted apply command that writes from another cwd",
    "migrate --write with residual problems names an anchored rooted check command that runs from another cwd",
    "add and close on a missing ledger name an anchored rooted skeleton install that creates the ledger from another cwd",
    "close refusals name anchored rooted close/add commands naming the entry, and the close command closes from another cwd",
    "add's missing-field refusal names an anchored rooted add example; no bare legacy flags remain and clean successes stay command-free",
    "preserved invariants: check/add/close semantics hold, repeated calls are deterministic, and the caller cwd stays empty",
)

LEGACY_PHRASES = (
    "`--migrate --write`",
    "`--check`",
    "`--add`",
    "`--close`",
    "`run init`",
    "pass --write to apply",
    "run `--migrate",
)

CANONICAL = """# Deferred Work

### DW-1: a finding
origin: code review of S-001, 2026-11-03
location: src/a.py:10
severity: high
reason: needs a follow-up
status: open
"""

CLOSED = """# Deferred Work

### DW-1: a finding
origin: code review of S-001, 2026-11-03
location: src/a.py:10
severity: high
reason: needs a follow-up
status: done 2026-12-01
resolution: already fixed
"""

LEGACY = """# Deferred work

## Deferred from: code review of S-001 (2026-11-03)

- 16-subscription cap unmeasured; a 17th watch evicts the oldest (`hooks/engine/modules/blackboard.py:109`). Pre-existing cap.
"""

MIXED_DUP = """# Deferred work

### DW-1: first
origin: review, 2026-11-01
status: open

### DW-1: duplicate
origin: review, 2026-11-02
status: open

## Deferred from: code review (2026-11-03)

- legacy item to migrate
"""

_BROKEN = False
_ORIG_ROOTED = None
_ORIG_SKELETON = None


def _load():
    spec = importlib.util.spec_from_file_location("deferred_work_bench", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(dw) -> None:
    global _ORIG_ROOTED, _ORIG_SKELETON
    if _ORIG_ROOTED is None:
        _ORIG_ROOTED = dw._rooted
        _ORIG_SKELETON = dw._skeleton_install
    if _BROKEN:
        dw._rooted = lambda _root, *args: " ".join(args)
        dw._skeleton_install = lambda _root: "run init"
    else:
        dw._rooted = _ORIG_ROOTED
        dw._skeleton_install = _ORIG_SKELETON


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _ledger(root, text: str) -> pathlib.Path:
    path = pathlib.Path(root) / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _call(dw, argv: list[str], *, cwd=None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = os.getcwd()
    if cwd is not None:
        os.chdir(str(cwd))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = dw.main(list(argv))
    finally:
        os.chdir(old)
    return rc, out.getvalue(), err.getvalue()


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(
        r"`(python3 \S+(?:deferred-work|skeleton)\.py [^`\n]+?)`", text)]


def _dw_anchored(command: str, root, *needles: str) -> bool:
    return (bool(command)
            and command.startswith("python3 " + str(SCRIPT) + " ")
            and command.endswith(f"--project-root {root}")
            and all(needle in command for needle in needles))


def _skeleton_anchored(command: str, root) -> bool:
    return (bool(command)
            and command.startswith("python3 " + str(SKELETON) + " --install ")
            and command.endswith(f"--project-root {root}"))


def _run(command: str, cwd, *subs: tuple[str, str]) -> dict:
    concrete = command
    for old, new in subs:
        concrete = concrete.replace(old, new)
    proc = subprocess.run(shlex.split(concrete), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip(), "command": concrete}


def _first(text: str) -> str:
    commands = _commands(text)
    return commands[0] if len(commands) == 1 else ""


def _probe_check_legacy(dw, root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    path = _ledger(project, LEGACY)
    rc, out, err = _call(dw, ["--check", "--project-root", str(project)], cwd=cwd)
    command = _first(out)
    proc = _run(command, cwd) if _dw_anchored(
        command, project.resolve(), "--migrate", "--write") else {"rc": -1, "out": ""}
    text = path.read_text(encoding="utf-8")
    ok = (rc == 0 and "un-migrated" in out
          and _dw_anchored(command, project.resolve(), "--migrate", "--write")
          and proc["rc"] == 0
          and "### DW-1:" in text and "## Deferred from:" not in text
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} command={command!r} run={proc!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_check_json(dw, root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    _ledger(project, LEGACY)
    rc, out, err = _call(dw, ["--check", "--json", "--project-root", str(project)], cwd=cwd)
    try:
        payload = json.loads(out)
    except Exception:
        payload = {}
    warnings = payload.get("warnings") or []
    warning = warnings[0] if len(warnings) == 1 else ""
    command = _first(warning)
    ok = (rc == 0 and len(warnings) == 1
          and payload.get("inventory", {}).get("legacy_items") == 1
          and _dw_anchored(command, project.resolve(), "--migrate", "--write")
          and "un-migrated" in warning
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} payload={payload!r} command={command!r}"


def _probe_migrate_dry_run(dw, root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    path = _ledger(project, LEGACY)
    before = path.read_text(encoding="utf-8")
    rc, out, err = _call(dw, ["--migrate", "--project-root", str(project)], cwd=cwd)
    command = _first(out)
    dry_text = path.read_text(encoding="utf-8")
    proc = _run(command, cwd) if _dw_anchored(
        command, project.resolve(), "--migrate", "--write") else {"rc": -1, "out": ""}
    after_text = path.read_text(encoding="utf-8")
    ok = (rc == 0 and "DRY RUN" in out and dry_text == before
          and _dw_anchored(command, project.resolve(), "--migrate", "--write")
          and proc["rc"] == 0
          and "### DW-1:" in after_text and "## Deferred from:" not in after_text
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} command={command!r} run={proc!r} unchanged={dry_text == before} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_migrate_residual_check(dw, root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    _ledger(project, MIXED_DUP)
    rc, out, err = _call(dw, ["--migrate", "--write", "--project-root", str(project)], cwd=cwd)
    command = _first(out)
    proc = _run(command, cwd) if _dw_anchored(
        command, project.resolve(), "--check") else {"rc": -1, "out": ""}
    ok = (rc == 1 and "still reports problems" in out
          and _dw_anchored(command, project.resolve(), "--check")
          and proc["rc"] == 1
          and "duplicate" in proc["out"] and "entries" in proc["out"]
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} command={command!r} run={proc!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_no_ledger_skeleton(dw, root):
    cwd = _cwd_of(root)
    results = []
    for action in ("add", "close"):
        project = pathlib.Path(root) / action
        argv = (["--add", "--title", "new thing", "--origin", "review, 2026-12-22"]
                if action == "add" else
                ["--close", "--id", "1", "--resolution", "done"])
        rc, out, err = _call(dw, [*argv, "--project-root", str(project)], cwd=cwd)
        command = _first(out)
        proc = _run(command, cwd) if _skeleton_anchored(
            command, project.resolve()) else {"rc": -1, "out": ""}
        ledger = project / LEDGER_REL
        after_rc, after_out, _ = _call(
            dw, [*argv, "--project-root", str(project)], cwd=cwd)
        created = ledger.is_file()
        results.append((action, rc, out, command, proc, created, after_rc))
    ok = (all(rc == 1 and "no ledger" in out
              and _skeleton_anchored(command, pathlib.Path(root).joinpath(action).resolve())
              and proc["rc"] == 0 and created and after_rc == 0
              for action, rc, out, command, proc, created, after_rc in results)
          and not list(cwd.iterdir()))
    return ok, f"results={results!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_close_refusals(dw, root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    path = _ledger(project, CANONICAL)
    resolved = project.resolve()
    ledger_resolved = _ledger(project, CANONICAL)

    rc_id, out_id, err_id = _call(dw, ["--close", "--project-root", str(project)], cwd=cwd)
    cmd_id = _first(err_id)
    id_ok = (rc_id == 1 and "--close needs --id" in err_id
             and _dw_anchored(cmd_id, resolved, "--close", "--resolution",
                              "DW-<n>"))

    rc_res, out_res, err_res = _call(
        dw, ["--close", "--id", "1", "--project-root", str(project)], cwd=cwd)
    text_res = out_res + err_res
    cmd_res = _first(text_res)
    res_ok = (rc_res == 1 and "--resolution" in text_res
              and _dw_anchored(cmd_res, resolved, "--close", "--id", "DW-1",
                               "--resolution", '"<outcome>"'))
    proc = _run(cmd_res, cwd, ('"<outcome>"', '"shipped fix"')) if res_ok else {"rc": -1, "out": ""}
    closed_text = ledger_resolved.read_text(encoding="utf-8")

    ledger_ler = _ledger(project, CANONICAL)
    rc_keep, out_keep, err_keep = _call(
        dw, ["--close", "--id", "1", "--resolution", "keep", "--decision",
             "keep-open", "--project-root", str(project)], cwd=cwd)
    text_keep = out_keep + err_keep
    cmd_keep = _first(text_keep)
    keep_ok = (rc_keep == 1 and "keep-open contradicts" in text_keep
               and _dw_anchored(cmd_keep, resolved, "--close", "--id", "DW-1",
                                "--resolution", '"<outcome>"'))

    _ledger(project, CLOSED)
    rc_closed, out_closed, err_closed = _call(
        dw, ["--close", "--id", "1", "--resolution", "different",
             "--project-root", str(project)], cwd=cwd)
    text_closed = out_closed + err_closed
    cmd_closed = _first(text_closed)
    closed_ok = (rc_closed == 1 and "already closed" in text_closed
                 and _dw_anchored(cmd_closed, resolved, "--add", "--title",
                                  "--origin"))
    proc_add = (_run(cmd_closed, cwd, ('"<title>"', '"new finding"'),
                     ('"<origin>"', '"review, 2026-12-22"'))
                if closed_ok else {"rc": -1, "out": ""})
    after_text = ledger_ler.read_text(encoding="utf-8")

    ok = (id_ok and res_ok and proc["rc"] == 0
          and "status: done " in closed_text
          and "resolution: shipped fix" in closed_text
          and keep_ok and closed_ok and proc_add["rc"] == 0
          and "### DW-2: new finding" in after_text
          and not list(cwd.iterdir()))
    return ok, f"id={cmd_id!r} res={cmd_res!r} run={proc!r} keep={cmd_keep!r} closed={cmd_closed!r} add={proc_add!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_add_example_and_legacy(dw, root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    resolved = project.resolve()
    _ledger(project, CANONICAL)
    rc_add, out_add, err_add = _call(dw, ["--add", "--project-root", str(project)], cwd=cwd)
    cmd_add = _first(err_add)
    add_ok = (rc_add == 1 and "--add needs --title, --origin" in err_add
              and _dw_anchored(cmd_add, resolved, "--add", "--title", "--origin",
                               '"<title>"', '"<origin>"'))

    empty = pathlib.Path(root) / "empty"
    _ledger(empty, CANONICAL)
    rc_clean, out_clean, _ = _call(dw, ["--check", "--project-root", str(empty)], cwd=cwd)
    clean_check_ok = rc_clean == 0 and not _commands(out_clean)

    rc_ok, out_ok, _ = _call(
        dw, ["--add", "--title", "second finding", "--origin", "review, 2026-12-22",
             "--project-root", str(project)], cwd=cwd)
    add_success_ok = rc_ok == 0 and "appended DW-2" in out_ok and not _commands(out_ok)

    rc_dup, out_dup, _ = _call(
        dw, ["--add", "--title", "second  finding!", "--origin", "review, 2026-12-23",
             "--project-root", str(project)], cwd=cwd)
    dedupe_ok = rc_dup == 0 and "seen-again" in out_dup and not _commands(out_dup)

    legacy_hits = []
    for probe_out in (out_add, err_add, out_clean, out_ok, out_dup):
        for phrase in LEGACY_PHRASES:
            if phrase in probe_out:
                legacy_hits.append((phrase, probe_out))
    ok = (add_ok and clean_check_ok and add_success_ok and dedupe_ok
          and not legacy_hits and not list(cwd.iterdir()))
    return ok, f"add={cmd_add!r} legacy={legacy_hits!r} clean={out_clean!r} dup={out_dup!r}"


def _probe_preserved_and_deterministic(dw, root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    path = _ledger(project, CANONICAL)
    first = _call(dw, ["--add", "--project-root", str(project)], cwd=cwd)
    second = _call(dw, ["--add", "--project-root", str(project)], cwd=cwd)
    deterministic = first == second

    rc_check, out_check, _ = _call(dw, ["--check", "--project-root", str(project)], cwd=cwd)
    rc_close, out_close, _ = _call(
        dw, ["--close", "--id", "1", "--resolution", "fixed",
             "--project-root", str(project)], cwd=cwd)
    text = path.read_text(encoding="utf-8")
    rc_repeat, out_repeat, _ = _call(
        dw, ["--close", "--id", "1", "--resolution", "fixed",
             "--project-root", str(project)], cwd=cwd)
    ok = (deterministic
          and rc_check == 0 and "open work: 1" in out_check
          and rc_close == 0 and "status: done" in out_close
          and "status: done " in text and "resolution: fixed" in text
          and rc_repeat == 0 and "already closed with this resolution" in out_repeat
          and not list(cwd.iterdir()))
    return ok, f"deterministic={deterministic} check={out_check!r} close={out_close!r} repeat={out_repeat!r} cwd={sorted(p.name for p in cwd.iterdir())}"


PROBES = (
    _probe_check_legacy,
    _probe_check_json,
    _probe_migrate_dry_run,
    _probe_migrate_residual_check,
    _probe_no_ledger_skeleton,
    _probe_close_refusals,
    _probe_add_example_and_legacy,
    _probe_preserved_and_deterministic,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    try:
        for name, probe in zip(PROBE_NAMES, PROBES):
            root = pathlib.Path(tempfile.mkdtemp(prefix="dw-cli-remedy-"))
            try:
                dw = _load()
                _install_control(dw)
                ok, detail = probe(dw, root)
                records.append({"check": name, "ok": bool(ok), "detail": detail,
                                "impl": "broken" if _BROKEN else "product"})
            except Exception as exc:
                records.append({"check": name, "ok": False,
                                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                                "impl": "broken" if _BROKEN else "product"})
            finally:
                shutil.rmtree(root, ignore_errors=True)
    finally:
        pass
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"deferred_work_cli_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
