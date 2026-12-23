#!/usr/bin/env python3
"""bench_gate_amend_refusal_remedy_quoting_root_anchoring — do --amend-plan refusals quote a runnable refill?

    python3 scripts/bench/bench_gate_amend_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-488/raw/samples.jsonl
    python3 scripts/bench/bench_gate_amend_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. --amend-plan with no --files on a spaced/apostrophe record and project prints the exact quoted anchored run_experiment.py command with the quoted files placeholder, the supplied reason quoted, and the resolved record and root; it drops the legacy bare wording and leaves the caller cwd empty
  2. --amend-plan with no --reason on a spaced/apostrophe record and project prints the exact quoted anchored run_experiment.py command with the supplied files and the quoted reason placeholder, drops the legacy bare wording, and leaves the caller cwd empty
  3. executing the printed missing-reason command from another spaced cwd after filling its quoted placeholder amends the diagnosed record, keeps valid output command-free, and leaves the caller cwd empty
  4. a copied run_experiment.py at a spaced/apostrophe plugin path quotes its own script path, executes its printed command with its copied engine, keeps clean amend output command-free, and live source keeps the quoting helper while dropping the legacy wording
  5. repeated refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own quoted script, record, and root, and leave caller cwds empty

`--broken` rewrites a copied script's refusal messages back to the bare
`--amend-plan requires --files/--reason` wording with no command, record,
placeholder, or root.

The metric is `gate_amend_refusal_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
ENGINE = ROOT / "hooks" / "engine" / "modules"
RECORD_REL = "docs/experiments/E-066.md"

THRESHOLD = "gate_amend_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "--amend-plan with no --files on a spaced/apostrophe record and project prints the exact quoted anchored run_experiment.py command with the quoted files placeholder, the supplied reason quoted, and the resolved record and root; it drops the legacy bare wording and leaves the caller cwd empty",
    "--amend-plan with no --reason on a spaced/apostrophe record and project prints the exact quoted anchored run_experiment.py command with the supplied files and the quoted reason placeholder, drops the legacy bare wording, and leaves the caller cwd empty",
    "executing the printed missing-reason command from another spaced cwd after filling its quoted placeholder amends the diagnosed record, keeps valid output command-free, and leaves the caller cwd empty",
    "a copied run_experiment.py at a spaced/apostrophe plugin path quotes its own script path, executes its printed command with its copied engine, keeps clean amend output command-free, and live source keeps the quoting helper while dropping the legacy wording",
    "repeated refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own quoted script, record, and root, and leave caller cwds empty",
)

LEGACY_PHRASES = (
    "--amend-plan requires --files (comma/space separated paths).",
    "--amend-plan requires --reason (why this file joined the plan).",
)
LEGACY_SOURCE = (
    'print("ERROR: --amend-plan requires --files (comma/space separated paths).",',
    'print("ERROR: --amend-plan requires --reason (why this file joined the plan).",',
)

PLAN_RECORD = """# E-066 — amendment refusal fixture

## Experiment: E-066 — amendment refusal fixture

- **Status:** planned
- **Theory:** fixture theory
- **Hypothesis:** H-066: "metric_accuracy == 1.0"
- **Measurement Metrics:** metric_accuracy == 1.0
- **Experiment Design:** fixture design
- **Code Scope:** none

## Implementation Plan (GRP)

- **Planned Files:** src/a.py, src/b.py
- **Amendments:** none
"""

_BROKEN = False


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1",
           "METODOLOJI_GATE_KEY": "ab" * 32}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _seed_record(project: pathlib.Path) -> pathlib.Path:
    path = project / RECORD_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(PLAN_RECORD, encoding="utf-8")
    return path


def _copy_plugin(root, broken: bool = False):
    plugin = (pathlib.Path(root) / "it's an amend plugin").resolve()
    scripts = plugin / "skills" / "research-experiment" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copytree(
        ENGINE, plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    text = SCRIPT.read_text(encoding="utf-8")
    if broken:
        old_files = (
            '    if not files:\n'
            '        print("ERROR: --amend-plan is missing --files (comma/space separated paths). "\n'
            '              f"Run: `{_gate_amend_command(record_path, None, reason, project_root)}`",\n'
            '              file=sys.stderr)\n'
            '        return 2')
        new_files = (
            '    if not files:\n'
            '        print("ERROR: --amend-plan requires --files (comma/space separated paths).",\n'
            '              file=sys.stderr)\n'
            '        return 2')
        old_reason = (
            '    if not reason or not reason.strip():\n'
            '        print("ERROR: --amend-plan is missing --reason (why this file joined the plan). "\n'
            '              f"Run: `{_gate_amend_command(record_path, files, None, project_root)}`",\n'
            '              file=sys.stderr)\n'
            '        return 2')
        new_reason = (
            '    if not reason or not reason.strip():\n'
            '        print("ERROR: --amend-plan requires --reason (why this file joined the plan).",\n'
            '              file=sys.stderr)\n'
            '        return 2')
        if old_files not in text or old_reason not in text:
            raise AssertionError("amend refusal blocks changed; update the bench control")
        text = text.replace(old_files, new_files, 1).replace(old_reason, new_reason, 1)
    target = scripts / "run_experiment.py"
    target.write_text(text, encoding="utf-8")
    return target


def _gate(script: pathlib.Path, cwd: pathlib.Path,
          *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(
        r"`(python3 [^`\n]*run_experiment\.py[^`\n]*)`", text)]


def _expected_cmd(script: pathlib.Path, record: pathlib.Path,
                  files_arg: str, reason_arg: str,
                  project: pathlib.Path) -> str:
    return " ".join([
        "python3", shlex.quote(str(script.resolve())),
        "--amend-plan", shlex.quote(str(record.resolve())),
        "--files", files_arg,
        "--reason", reason_arg,
        "--project-root", shlex.quote(str(project.resolve())),
    ])


def _legacy(out: str) -> list[str]:
    return [phrase for phrase in LEGACY_PHRASES if phrase in out]


def _run_printed(command: str, cwd: pathlib.Path,
                 replacements: dict[str, str]) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_exact_missing_files(root):
    script = _copy_plugin(root, _BROKEN) if _BROKEN else SCRIPT
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "missing files cwd")
    record = _seed_record(project)
    reason = "it's a new file for the plan"
    proc = _gate(script, cwd, "--amend-plan", str(record),
                 "--reason", reason, "--project-root", str(project))
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected_cmd(
        script, record, '"<comma-or-space-separated paths>"',
        shlex.quote(reason), project)
    legacy = _legacy(out)
    ok = (proc.returncode == 2 and len(cmds) == 1
          and cmds[0] == expected
          and "--amend-plan" in cmds[0]
          and '"<comma-or-space-separated paths>"' in cmds[0]
          and "--project-root" in cmds[0]
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_exact_missing_reason(root):
    script = _copy_plugin(root, _BROKEN) if _BROKEN else SCRIPT
    project = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "missing reason cwd")
    record = _seed_record(project)
    proc = _gate(script, cwd, "--amend-plan", str(record),
                 "--files", "src/c.py", "--project-root", str(project))
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected_cmd(
        script, record, "src/c.py", '"<why this file joined the plan>"',
        project)
    legacy = _legacy(out)
    ok = (proc.returncode == 2 and len(cmds) == 1
          and cmds[0] == expected
          and "--files src/c.py" in cmds[0]
          and '"<why this file joined the plan>"' in cmds[0]
          and "--project-root" in cmds[0]
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_printed(root):
    script = _copy_plugin(root, _BROKEN) if _BROKEN else SCRIPT
    project = (pathlib.Path(root) / "exec it's project").resolve()
    cwd = _cwd(root, "exec cwd")
    record = _seed_record(project)
    proc = _gate(script, cwd, "--amend-plan", str(record),
                 "--files", "src/c.py", "--project-root", str(project))
    cmds = _commands(proc.stdout + proc.stderr)
    if len(cmds) != 1:
        return False, f"cmds={cmds!r}"
    run_cwd = _cwd(root, "other call cwd")
    amended = _run_printed(cmds[0], run_cwd, {
        "<why this file joined the plan>": "needed for the fix",
    })
    text = record.read_text(encoding="utf-8")
    out = amended.stdout + amended.stderr
    ok = (amended.returncode == 0
          and "Amendment AMEND-1 appended" in out
          and "AMEND-1" in text and "src/c.py" in text
          and 'reason="needed for the fix"' in text
          and "`" not in out
          and not list(run_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"amend_rc={amended.returncode} out={out!r} "
                f"record_amended={'AMEND-1' in text} "
                f"cmd_free={'`' not in out} "
                f"cwd_empty={not list(run_cwd.iterdir())}")


def _probe_copied_plugin_and_source(root):
    plugin_script = _copy_plugin(root, _BROKEN)
    project = (pathlib.Path(root) / "copied it's project").resolve()
    cwd = _cwd(root, "copied cwd")
    record = _seed_record(project)
    proc = _gate(plugin_script, cwd, "--amend-plan", str(record),
                 "--files", "src/d.py", "--project-root", str(project))
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected_cmd(
        plugin_script, record, "src/d.py",
        '"<why this file joined the plan>"', project)
    if len(cmds) != 1:
        return False, f"rc={proc.returncode} cmds={cmds!r} out={out!r}"
    run_cwd = _cwd(root, "another copied cwd")
    amended = _run_printed(cmds[0], run_cwd, {
        "<why this file joined the plan>": "copied plugin reason",
    })
    amend_out = amended.stdout + amended.stderr
    text = record.read_text(encoding="utf-8")
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = not any(phrase in source for phrase in LEGACY_SOURCE)
    helpers = all(token in source for token in (
        "def _gate_amend_command(",
        "_gate_amend_command(record_path, None, reason, project_root)",
        "_gate_amend_command(record_path, files, None, project_root)",
    ))
    ok = (proc.returncode == 2 and cmds[0] == expected
          and str(plugin_script.resolve()) in shlex.split(cmds[0])
          and amended.returncode == 0
          and "Amendment AMEND-1 appended" in amend_out
          and "`" not in amend_out
          and "AMEND-1" in text
          and legacy_absent and helpers
          and not list(run_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"refusal_rc={proc.returncode} cmd_exact={cmds[0] == expected} "
                f"amend_rc={amended.returncode} "
                f"cmd_free={'`' not in amend_out} "
                f"legacy_absent={legacy_absent} helpers={helpers} "
                f"cwd_empty={not list(run_cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _copy_plugin(root, _BROKEN) if _BROKEN else SCRIPT
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    record_a = _seed_record(project_a)
    record_b = _seed_record(project_b)
    first = _gate(script, cwd, "--amend-plan", str(record_a),
                  "--files", "src/a.py", "--project-root", str(project_a))
    second = _gate(script, cwd, "--amend-plan", str(record_a),
                   "--files", "src/a.py", "--project-root", str(project_a))
    third = _gate(script, cwd, "--amend-plan", str(record_b),
                  "--files", "src/a.py", "--project-root", str(project_b))
    first_out = first.stdout + first.stderr
    second_out = second.stdout + second.stderr
    third_out = third.stdout + third.stderr
    cmd_a = _commands(first_out)
    cmd_b = _commands(third_out)
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    script_path = str(script.resolve())
    record_a_str = str(record_a.resolve())
    record_b_str = str(record_b.resolve())
    isolated = (script_path in tokens_a and script_path in tokens_b
                and record_a_str in tokens_a and record_b_str in tokens_b
                and record_a_str not in tokens_b and record_b_str not in tokens_a
                and str(project_a.resolve()) in tokens_a
                and str(project_b.resolve()) in tokens_b
                and str(project_a.resolve()) not in tokens_b
                and str(project_b.resolve()) not in tokens_a)
    ok = (first.returncode == second.returncode == third.returncode == 2
          and first_out == second_out
          and first_out != third_out
          and isolated
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first_out == second_out} "
                f"differs={first_out != third_out} isolated={isolated} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_missing_files,
    _probe_exact_missing_reason,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e488-amend-remedy-"))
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
    print("gate_amend_refusal_remedy_quoting_root_anchoring_accuracy="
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
