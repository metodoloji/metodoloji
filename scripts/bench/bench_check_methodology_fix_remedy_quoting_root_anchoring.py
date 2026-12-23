#!/usr/bin/env python3
"""bench_check_methodology_fix_remedy_quoting_root_anchoring — does the failure remedy run from another cwd?

    python3 scripts/bench/bench_check_methodology_fix_remedy_quoting_root_anchoring.py --samples docs/experiments/E-482/raw/samples.jsonl
    python3 scripts/bench/bench_check_methodology_fix_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check-methodology failure on a fixture with a spaced/apostrophe plugin root and project prints the exact quoted anchored self --fix command carrying OPENHANDS_PROJECT_DIR with the resolved project root, drops the old bare `Run with --fix` wording, and leaves the caller cwd empty
  2. executing the printed --fix command from another spaced cwd creates the diagnosed project's missing methodology directories, leaves the caller cwd empty, and keeps the fixture plugin isolated
  3. a clean CHECK 2 run on the live repo emits command-free output while the live source carries the quoted anchored remedy and drops the legacy bare line
  4. repeated failure runs across two spaced/apostrophe project roots are byte-identical, anchor each command at its own root and quoted plugin script path, and leave caller cwds empty

`--broken` restores the pre-fix bare wording
(`Run with --fix to auto-create missing directories`) with no script path, no
project root, and no quoting.

The metric is `check_methodology_fix_remedy_quoting_root_anchoring_accuracy`.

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

THRESHOLD = (
    "check_methodology_fix_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "check-methodology failure on a fixture with a spaced/apostrophe plugin root and project prints the exact quoted anchored self --fix command carrying OPENHANDS_PROJECT_DIR with the resolved project root, drops the old bare `Run with --fix` wording, and leaves the caller cwd empty",
    "executing the printed --fix command from another spaced cwd creates the diagnosed project's missing methodology directories, leaves the caller cwd empty, and keeps the fixture plugin isolated",
    "a clean CHECK 2 run on the live repo emits command-free output while the live source carries the quoted anchored remedy and drops the legacy bare line",
    "repeated failure runs across two spaced/apostrophe project roots are byte-identical, anchor each command at its own root and quoted plugin script path, and leave caller cwds empty",
)

LEGACY_SOURCE = (
    "Run with --fix to auto-create missing directories",
)

LEGACY_OUTPUT = (
    "Run with --fix",
)

_BROKEN = False


def _env(project: pathlib.Path, plugin: pathlib.Path) -> dict:
    env = {**os.environ,
           "OPENHANDS_PROJECT_DIR": str(project),
           "METODOLOJI_PLUGIN_ROOT": str(plugin),
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT",
                "METODOLOJI_PLUGIN_ROOT"):
        env.pop(key, None)
    env["METODOLOJI_PLUGIN_ROOT"] = str(plugin)
    return env


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _build_plugin(root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    plugin = (pathlib.Path(root) / "it's my plugin").resolve()
    (plugin / "scripts").mkdir(parents=True)
    script = plugin / "scripts" / "check-methodology.sh"
    if _BROKEN:
        source = CHECK.read_text(encoding="utf-8")
        old = (
            '    echo "   Auto-create missing directories: '
            '\\`OPENHANDS_PROJECT_DIR=$(_sq "$PROJECT_ROOT") '
            'sh $(_sq "$SCRIPT_DIR/check-methodology.sh") --fix\\`"')
        new = '    echo "   Run with --fix to auto-create missing directories"'
        if old not in source:
            raise AssertionError("could not rewrite check-methodology.sh for --broken")
        script.write_text(source.replace(old, new, 1), encoding="utf-8")
    else:
        shutil.copy2(CHECK, script)
    (plugin / "hooks" / "scripts").mkdir(parents=True)
    (plugin / "hooks" / "scripts" / "hook-entry.sh").write_text(
        "#!/bin/sh\n", encoding="utf-8")
    shutil.copytree(
        ROOT / "hooks" / "engine" / "modules",
        plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(
        ROOT / "templates", plugin / "templates",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return plugin, script


def _sq(text: str) -> str:
    return "'" + str(text).replace("'", "'\\''") + "'"


def _expected_cmd(script: pathlib.Path, project: pathlib.Path) -> str:
    return " ".join([
        f"OPENHANDS_PROJECT_DIR={_sq(str(pathlib.Path(project).resolve()))}",
        "sh", _sq(str(script)), "--fix",
    ])


def _check(project: pathlib.Path, plugin: pathlib.Path, cwd: pathlib.Path,
           script: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["sh", str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(project, plugin))


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(r"`([^`\n]+)`", text)]


def _hint_line(out: str) -> str:
    for line in out.splitlines():
        if "--fix" in line and "Auto-create" in line:
            return line
    return ""


def _run_printed(command: str, cwd: pathlib.Path, home: pathlib.Path) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    if len(tokens) < 2 or tokens[0] != "OPENHANDS_PROJECT_DIR" and not tokens[0].startswith("OPENHANDS_PROJECT_DIR="):
        raise AssertionError(f"unexpected remediation shape: {command!r}")
    env = {**os.environ,
           "HOME": str(home),
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("OPENHANDS_PROJECT_DIR", "CLAUDE_PROJECT_DIR",
                "METODOLOJI_PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT"):
        env.pop(key, None)
    return subprocess.run(
        ["sh", "-c", command], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=300,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=env)


def _probe_exact(root):
    plugin, script = _build_plugin(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "exact cwd")
    proc = _check(project, plugin, cwd, script, "--only", "2")
    out = proc.stdout + proc.stderr
    line = _hint_line(out)
    cmds = _commands(line)
    expected = _expected_cmd(script, project)
    legacy = [phrase for phrase in LEGACY_OUTPUT if phrase in out]
    tokens = shlex.split(cmds[0]) if len(cmds) == 1 else []
    ok = (proc.returncode == 1 and len(cmds) == 1
          and cmds[0] == expected
          and f"OPENHANDS_PROJECT_DIR={project}" in tokens
          and str(script) in tokens
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} line={line!r} cmds={cmds!r} "
                f"expected={expected!r} legacy={legacy} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute(root):
    plugin, script = _build_plugin(root)
    project = (pathlib.Path(root) / "exec it's project").resolve()
    project.mkdir(parents=True, exist_ok=True)
    cwd = _cwd(root, "exec cwd")
    proc = _check(project, plugin, cwd, script, "--only", "2")
    cmds = _commands(_hint_line(proc.stdout + proc.stderr))
    if len(cmds) != 1:
        return False, f"cmds={cmds!r}"
    run_cwd = _cwd(root, "other call cwd")
    home = _cwd(root, "isolated home")
    result = _run_printed(cmds[0], run_cwd, home)
    expected_dirs = (
        project / "docs" / "development",
        project / "docs" / "development" / "stories",
        project / "docs" / "quality",
        project / "docs" / "experiments",
    )
    dirs_ok = all(path.is_dir() for path in expected_dirs)
    plugin_untouched = not (plugin / "docs").exists()
    ok = (result.returncode in (0, 1) and dirs_ok and plugin_untouched
          and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"rc={result.returncode} dirs_ok={dirs_ok} "
                f"plugin_untouched={plugin_untouched} "
                f"run_cwd_empty={not list(run_cwd.iterdir())} "
                f"cwd_empty={not list(cwd.iterdir())} "
                f"stderr={result.stderr[-200:]!r}")


def _probe_benign_and_source(root):
    cwd = _cwd(root, "benign cwd")
    env = {**os.environ,
           "OPENHANDS_PROJECT_DIR": str(ROOT.resolve()),
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT",
                "METODOLOJI_PLUGIN_ROOT"):
        env.pop(key, None)
    proc = subprocess.run(
        ["sh", str(CHECK), "--only", "2"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, stdin=subprocess.DEVNULL, cwd=str(cwd), env=env)
    out = proc.stdout + proc.stderr
    benign = (proc.returncode == 0
              and "`" not in out
              and "--fix" not in out
              and "OPENHANDS_PROJECT_DIR" not in out
              and not list(cwd.iterdir()))
    source = CHECK.read_text(encoding="utf-8")
    legacy_absent = not any(phrase in source for phrase in LEGACY_SOURCE)
    helper = (
        'Auto-create missing directories: '
        '\\`OPENHANDS_PROJECT_DIR=$(_sq "$PROJECT_ROOT") '
        'sh $(_sq "$SCRIPT_DIR/check-methodology.sh") --fix\\`')
    helpers = helper in source
    ok = benign and legacy_absent and helpers
    return ok, (f"benign={benign} legacy_absent={legacy_absent} "
                f"helpers={helpers} rc={proc.returncode}")


def _probe_two_roots_deterministic(root):
    plugin, script = _build_plugin(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    first = _check(project_a, plugin, cwd, script, "--only", "2")
    second = _check(project_a, plugin, cwd, script, "--only", "2")
    third = _check(project_b, plugin, cwd, script, "--only", "2")
    first_out = first.stdout + first.stderr
    second_out = second.stdout + second.stderr
    third_out = third.stdout + third.stderr
    cmd_a = _commands(_hint_line(first_out))
    cmd_b = _commands(_hint_line(third_out))
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    root_a = f"OPENHANDS_PROJECT_DIR={project_a}"
    root_b = f"OPENHANDS_PROJECT_DIR={project_b}"
    isolated = (root_a in tokens_a and root_b not in tokens_a
                and root_b in tokens_b and root_a not in tokens_b)
    quoted = str(script) in tokens_a and str(script) in tokens_b
    ok = (first.returncode == second.returncode == third.returncode == 1
          and first_out == second_out
          and first_out != third_out
          and isolated and quoted
          and cmd_a == [_expected_cmd(script, project_a)]
          and cmd_b == [_expected_cmd(script, project_b)]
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e482-check-fix-"))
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
    print("check_methodology_fix_remedy_quoting_root_anchoring_accuracy="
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
