#!/usr/bin/env python3
"""bench_check_methodology_deferred_migrate_remedy_quoting_root_anchoring — does CHECK 9's migrate remedy run from another cwd?

    python3 scripts/bench/bench_check_methodology_deferred_migrate_remedy_quoting_root_anchoring.py --samples docs/experiments/E-477/raw/samples.jsonl
    python3 scripts/bench/bench_check_methodology_deferred_migrate_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check-methodology CHECK 9 on a fixture with a legacy ledger, a spaced/apostrophe plugin root, and a spaced/apostrophe project prints the exact quoted anchored deferred-work migrate command with --project-root, drops the old unquoted bare wording, and leaves the caller cwd empty
  2. executing the printed migrate command from another spaced cwd converts the diagnosed ledger to canonical entries, leaves the caller cwd empty, and a follow-up CHECK 9 is clean and command-free
  3. a clean canonical ledger emits command-free CHECK 9 output while the live source carries the quoted anchored remedy and drops the legacy unquoted line
  4. repeated CHECK 9 runs across two spaced/apostrophe project roots are byte-identical, anchor each warning at its own root and quoted plugin path, and leave caller cwds empty

`--broken` restores the pre-fix unquoted bare migrate line
(`python3 $METODOLOJI_ROOT/.../deferred-work.py --migrate --write`) with no
script/root quoting and no --project-root.

The metric is `check_methodology_deferred_migrate_remedy_quoting_root_anchoring_accuracy`.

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
CHECK = ROOT / "scripts" / "check-methodology.sh"
LEDGER_REL = "docs/development/native/deferred-work.md"

THRESHOLD = (
    "check_methodology_deferred_migrate_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "check-methodology CHECK 9 on a fixture with a legacy ledger, a spaced/apostrophe plugin root, and a spaced/apostrophe project prints the exact quoted anchored deferred-work migrate command with --project-root, drops the old unquoted bare wording, and leaves the caller cwd empty",
    "executing the printed migrate command from another spaced cwd converts the diagnosed ledger to canonical entries, leaves the caller cwd empty, and a follow-up CHECK 9 is clean and command-free",
    "a clean canonical ledger emits command-free CHECK 9 output while the live source carries the quoted anchored remedy and drops the legacy unquoted line",
    "repeated CHECK 9 runs across two spaced/apostrophe project roots are byte-identical, anchor each warning at its own root and quoted plugin path, and leave caller cwds empty",
)

LEGACY_OUTPUT = (
    "migrate: python3 ",
    "deferred-work.py --migrate --write (",
)

LEGACY_SOURCE = (
    "migrate: python3 $METODOLOJI_ROOT/skills/code-review/scripts/deferred-work.py --migrate --write",
)

LEGACY_LEDGER = """# Deferred work

## Deferred from: code review of S-001 (2026-11-03)

- 16-subscription cap unmeasured; a 17th watch evicts the oldest (`hooks/engine/modules/blackboard.py:109`). Pre-existing cap.
"""

CANONICAL_LEDGER = """# Deferred Work

### DW-1: a finding
origin: code review of S-001, 2026-11-03
location: src/a.py:10
severity: high
reason: needs a follow-up
status: open
"""

_BROKEN = False


def _env(project: pathlib.Path, plugin: pathlib.Path) -> dict:
    env = {**os.environ,
           "OPENHANDS_PROJECT_DIR": str(project),
           "METODOLOJI_PLUGIN_ROOT": str(plugin),
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT"):
        env.pop(key, None)
    return env


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _ledger(project: pathlib.Path, text: str) -> pathlib.Path:
    path = project / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _build_plugin(root: pathlib.Path) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's my plugin").resolve()
    (plugin / "hooks" / "scripts").mkdir(parents=True)
    shutil.copytree(
        ROOT / "hooks" / "engine" / "modules",
        plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (plugin / "skills" / "code-review" / "scripts").mkdir(parents=True)
    shutil.copy2(
        ROOT / "skills" / "code-review" / "scripts" / "deferred-work.py",
        plugin / "skills" / "code-review" / "scripts" / "deferred-work.py")
    return plugin


def _legacy_script_copy(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return CHECK
    path = pathlib.Path(root) / "check-methodology.sh"
    source = CHECK.read_text(encoding="utf-8")
    pattern = re.compile(
        r'log_warn "deferred-work: \$\{DW_OPEN_ALL:-0\} open '
        r'\(\$\{DW_LEGACY_ITEMS:-0\} un-migrated legacy item\(s\)\) — migrate '
        r'with .*?\(\$DW_REL\)"')
    replacement = (
        'log_warn "deferred-work: ${DW_OPEN_ALL:-0} open '
        '(${DW_LEGACY_ITEMS:-0} un-migrated legacy item(s)) — migrate: '
        'python3 $METODOLOJI_ROOT/skills/code-review/scripts/deferred-work.py '
        '--migrate --write ($DW_REL)"')
    source, count = pattern.subn(lambda _m: replacement, source, count=1)
    if count != 1:
        raise AssertionError("could not rewrite check-methodology.sh for --broken")
    path.write_text(source, encoding="utf-8")
    return path


def _check(project: pathlib.Path, plugin: pathlib.Path, cwd: pathlib.Path,
           script: pathlib.Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["sh", str(script or CHECK), "--only", "9"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(project, plugin))


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(r"`(python3 [^`\n]+?)`", text)]


def _warning_line(out: str) -> str:
    for line in out.splitlines():
        if "deferred-work:" in line and "migrate" in line:
            return line
    return ""


def _sq(text: str) -> str:
    return "'" + str(text).replace("'", "'\\''") + "'"


def _expected_cmd(plugin: pathlib.Path, project: pathlib.Path) -> str:
    script = plugin / "skills" / "code-review" / "scripts" / "deferred-work.py"
    return " ".join([
        "python3", _sq(str(script)),
        "--migrate", "--write",
        "--project-root", _sq(str(pathlib.Path(project).resolve())),
    ])


def _run_printed(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env={
                              **os.environ,
                              "METODOLOJI_BLACKBOARD_BACKEND": "json",
                              "METODOLOJI_NO_BLACKBOARD": "1"})


def _probe_exact(root):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "exact cwd")
    _ledger(project, LEGACY_LEDGER)
    script = _legacy_script_copy(root)
    proc = _check(project, plugin, cwd, script)
    out = proc.stdout + proc.stderr
    line = _warning_line(out)
    cmds = _commands(line)
    expected = _expected_cmd(plugin, project)
    legacy = [phrase for phrase in LEGACY_OUTPUT if phrase in out]
    ok = (proc.returncode == 0 and len(cmds) == 1
          and cmds[0] == expected
          and "--migrate --write" in cmds[0]
          and "--project-root" in cmds[0]
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} line={line!r} cmds={cmds!r} "
                f"expected={expected!r} legacy={legacy} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute(root):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / "exec it's project").resolve()
    cwd = _cwd(root, "exec cwd")
    ledger = _ledger(project, LEGACY_LEDGER)
    script = _legacy_script_copy(root)
    proc = _check(project, plugin, cwd, script)
    cmds = _commands(_warning_line(proc.stdout + proc.stderr))
    if len(cmds) != 1:
        return False, f"cmds={cmds!r}"
    run_cwd = _cwd(root, "other call cwd")
    migrate = _run_printed(cmds[0], run_cwd)
    text = ledger.read_text(encoding="utf-8")
    follow = _check(project, plugin, cwd, script)
    follow_out = follow.stdout + follow.stderr
    ok = (migrate.returncode == 0
          and "### DW-1:" in text and "## Deferred from:" not in text
          and follow.returncode == 0
          and not _commands(follow_out)
          and "un-migrated" not in follow_out
          and not list(run_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"migrate_rc={migrate.returncode} migrated={'### DW-1:' in text} "
                f"follow_rc={follow.returncode} "
                f"follow_cmds={_commands(follow_out)!r} "
                f"cwd_empty={not list(run_cwd.iterdir())}")


def _probe_benign_and_source(root):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / "benign it's project").resolve()
    cwd = _cwd(root, "benign cwd")
    _ledger(project, CANONICAL_LEDGER)
    proc = _check(project, plugin, cwd, _legacy_script_copy(root))
    out = proc.stdout + proc.stderr
    benign = (proc.returncode == 0
              and "deferred-work:" in out
              and "`" not in out
              and "python3" not in out
              and "--project-root" not in out
              and not list(cwd.iterdir()))
    source = CHECK.read_text(encoding="utf-8")
    legacy_absent = not any(phrase in source for phrase in LEGACY_SOURCE)
    helpers = all(token in source for token in (
        '_sq "$METODOLOJI_ROOT/skills/code-review/scripts/deferred-work.py"',
        "--migrate --write --project-root $(_sq \"$PROJECT_ROOT\")",
        "migrate with \\`python3 "))
    ok = benign and legacy_absent and helpers
    return ok, (f"benign={benign} legacy_absent={legacy_absent} "
                f"helpers={helpers} rc={proc.returncode}")


def _probe_two_roots_deterministic(root):
    plugin = _build_plugin(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    _ledger(project_a, LEGACY_LEDGER)
    _ledger(project_b, LEGACY_LEDGER)
    script = _legacy_script_copy(root)
    first = _check(project_a, plugin, cwd, script)
    second = _check(project_a, plugin, cwd, script)
    third = _check(project_b, plugin, cwd, script)
    first_out = first.stdout + first.stderr
    second_out = second.stdout + second.stderr
    third_out = third.stdout + third.stderr
    cmd_a = _commands(_warning_line(first_out))
    cmd_b = _commands(_warning_line(third_out))
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    root_a = str(project_a)
    root_b = str(project_b)
    script_path = str(plugin / "skills" / "code-review" / "scripts" / "deferred-work.py")
    isolated = (root_a in tokens_a and root_b not in tokens_a
                and root_b in tokens_b and root_a not in tokens_b)
    quoted = script_path in tokens_a and script_path in tokens_b
    ok = (first.returncode == second.returncode == third.returncode == 0
          and first_out == second_out
          and first_out != third_out
          and isolated and quoted
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first_out == second_out} "
                f"differs={first_out != third_out} isolated={isolated} "
                f"quoted={quoted} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact,
    _probe_execute,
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
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="e477-check9-migrate-"))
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
    print("check_methodology_deferred_migrate_remedy_quoting_root_anchoring_accuracy="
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
