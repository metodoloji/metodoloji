#!/usr/bin/env python3
"""bench_gate_cli_missing_arg_remedy_quoting_root_anchoring — do gate CLI missing-arg refusals quote runnable commands?

    python3 scripts/bench/bench_gate_cli_missing_arg_remedy_quoting_root_anchoring.py --samples docs/experiments/E-498/raw/samples.jsonl
    python3 scripts/bench/bench_gate_cli_missing_arg_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. --verify without --record on a spaced/apostrophe cwd and explicit root prints the exact quoted anchored run_experiment.py verify command with the record placeholder, preserves --strict-evidence, drops the legacy bare wording, and leaves the caller cwd empty
  2. --reproduce without --record prints the exact quoted anchored reproduce command with the record placeholder and resolved explicit project root, drops the legacy bare wording, and leaves the caller cwd empty
  3. a bare gate invocation without --record prints the exact quoted anchored gate command with record and measurement placeholders and the quoted invocation cwd as --project-root, drops the legacy bare wording, and leaves the caller cwd empty
  4. a gate invocation with --record but no --run prints the exact quoted anchored gate command with the resolved quoted record and project root and the measurement placeholder, drops the legacy bare wording, and leaves the caller cwd empty
  5. printed verify, reproduce, and missing-run commands execute from another spaced cwd after placeholder substitution: verify returns undecided for the diagnosed record, reproduce re-runs the fixture command and reports REPRODUCED, and the gate command reads the record rather than failing argparse; caller cwds stay empty
  6. a copied run_experiment.py at a spaced/apostrophe plugin path quotes its own script path and runs its printed verify command; live source keeps the quoting helper and drops the legacy bare lines; a clean --check-secret stays command-free and caller cwds stay empty
  7. repeated refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own quoted script and root, and leave caller cwds empty

`--broken` rewrites a copied script's four refusal blocks back to the legacy
bare `ap.error` option names with no anchored command, record placeholder, or
project root.

The metric is `gate_cli_missing_arg_remedy_quoting_root_anchoring_accuracy`.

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

THRESHOLD = "gate_cli_missing_arg_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "--verify without --record on a spaced/apostrophe cwd and explicit root prints the exact quoted anchored run_experiment.py verify command with the record placeholder, preserves --strict-evidence, drops the legacy bare wording, and leaves the caller cwd empty",
    "--reproduce without --record prints the exact quoted anchored reproduce command with the record placeholder and resolved explicit project root, drops the legacy bare wording, and leaves the caller cwd empty",
    "a bare gate invocation without --record prints the exact quoted anchored gate command with record and measurement placeholders and the quoted invocation cwd as --project-root, drops the legacy bare wording, and leaves the caller cwd empty",
    "a gate invocation with --record but no --run prints the exact quoted anchored gate command with the resolved quoted record and project root and the measurement placeholder, drops the legacy bare wording, and leaves the caller cwd empty",
    "printed verify, reproduce, and missing-run commands execute from another spaced cwd after placeholder substitution: verify returns undecided for the diagnosed record, reproduce re-runs the fixture command and reports REPRODUCED, and the gate command reads the record rather than failing argparse; caller cwds stay empty",
    "a copied run_experiment.py at a spaced/apostrophe plugin path quotes its own script path and runs its printed verify command; live source keeps the quoting helper and drops the legacy bare lines; a clean --check-secret stays command-free and caller cwds stay empty",
    "repeated refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own quoted script and root, and leave caller cwds empty",
)

LEGACY_PHRASES = (
    "--verify requires --record",
    "--reproduce requires --record",
    "need --record",
    "need --run <measurement command>",
)
LEGACY_SOURCE = (
    'ap.error("--verify requires --record")',
    'ap.error("--reproduce requires --record")',
    'ap.error("need --record")',
    'ap.error("need --run <measurement command>',
)

RECORD_PLACEHOLDER = '"<absolute experiment record .md>"'
RUN_PLACEHOLDER = '"<measurement command>"'

DRAFT_RECORD = """# E-066 — gate refusal fixture

## Experiment: E-066 — gate refusal fixture

- **Status:** planned
- **Theory:** fixture theory
- **Hypothesis:** H-066: "metric_accuracy == 1.0"
- **Measurement Metrics:** metric_accuracy == 1.0
- **Experiment Design:** fixture design
- **Code Scope:** none
"""

REPRO_RECORD = """# E-001 — reproduce fixture

## Experiment: E-001 — reproduce fixture

- **Status:** complete
- **Theory:** fixture
- **Hypothesis:** H-001: "metric_accuracy == 1.0"
- **Measurement Metrics:** metric_accuracy == 1.0
- **Experiment Design:** fixture
- **Code Scope:** none
- **Measurement Command:** python3 -c "print('metric_accuracy=1.00 (1/1)')"
- **Raw Results:** measured=1.00 (1/1)
- **Decision:** APPROVED
- **Gate Evidence:** measured=1.00 claim="metric_accuracy == 1.0" GATE-OK-E-001-abc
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


def _seed_record(project: pathlib.Path, name: str = "docs/experiments/E-066.md",
                 text: str = DRAFT_RECORD) -> pathlib.Path:
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _copy_plugin(root, broken: bool = False) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a gate plugin").resolve()
    scripts = plugin / "skills" / "research-experiment" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copytree(
        ENGINE, plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    text = SCRIPT.read_text(encoding="utf-8")
    if broken:
        blocks = (
            (
                '    if args.verify:\n'
                '        if not args.record:\n'
                '            print("ERROR: --verify needs --record. Run: "\n'
                '                  f"`{_gate_cli_missing_command(\'verify\', project_root=args.project_root, strict_evidence=args.strict_evidence)}`",\n'
                '                  file=sys.stderr)\n'
                '            return 2',
                '    if args.verify:\n'
                '        if not args.record:\n'
                '            ap.error("--verify requires --record")',
            ),
            (
                '    if args.reproduce:\n'
                '        if not args.record:\n'
                '            print("ERROR: --reproduce needs --record. Run: "\n'
                '                  f"`{_gate_cli_missing_command(\'reproduce\', project_root=args.project_root)}`",\n'
                '                  file=sys.stderr)\n'
                '            return 2',
                '    if args.reproduce:\n'
                '        if not args.record:\n'
                '            ap.error("--reproduce requires --record")',
            ),
            (
                '    if not args.record:\n'
                '        print("ERROR: gate needs --record and --run. Run: "\n'
                '              f"`{_gate_cli_missing_command(\'gate\', project_root=args.project_root)}`",\n'
                '              file=sys.stderr)\n'
                '        return 2',
                '    if not args.record:\n'
                '        ap.error("need --record")',
            ),
            (
                '    if not args.run:\n'
                '        print("ERROR: gate needs --run. Run: "\n'
                '              f"`{_gate_cli_missing_command(\'run\', record_path=args.record, project_root=args.project_root)}`",\n'
                '              file=sys.stderr)\n'
                '        return 2',
                '    if not args.run:\n'
                '        ap.error("need --run <measurement command> — the gate runs the measurement itself; "\n'
                '                 "operator-declared values are not accepted")',
            ),
        )
        for current, legacy in blocks:
            if current not in text:
                raise AssertionError("gate refusal block changed; update bench control")
            text = text.replace(current, legacy, 1)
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


def _legacy(out: str) -> list[str]:
    return [phrase for phrase in LEGACY_PHRASES if phrase in out]


def _expected(script: pathlib.Path, mode: str, project: pathlib.Path,
              record: pathlib.Path | None = None,
              strict_evidence: bool = False) -> str:
    record_arg = (shlex.quote(str(record.resolve())) if record
                  else RECORD_PLACEHOLDER)
    parts = ["python3", shlex.quote(str(script.resolve()))]
    if mode == "verify":
        parts.append("--verify")
        if strict_evidence:
            parts.append("--strict-evidence")
    elif mode == "reproduce":
        parts.append("--reproduce")
    parts += ["--record", record_arg]
    if mode in ("gate", "run"):
        parts += ["--run", RUN_PLACEHOLDER]
    parts += ["--project-root", shlex.quote(str(project.resolve()))]
    return " ".join(parts)


def _run_printed(command: str, cwd: pathlib.Path,
                 replacements: dict[str, str]) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_exact_verify(root):
    script = _copy_plugin(root, _BROKEN) if _BROKEN else SCRIPT
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "verify cwd")
    proc = _gate(script, cwd, "--verify", "--strict-evidence",
                 "--project-root", str(project))
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(script, "verify", project, strict_evidence=True)
    legacy = _legacy(out)
    ok = (proc.returncode == 2 and len(cmds) == 1
          and cmds[0] == expected
          and "--strict-evidence" in cmds[0]
          and RECORD_PLACEHOLDER in cmds[0]
          and "--project-root" in cmds[0]
          and not legacy and "usage:" not in out
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_exact_reproduce(root):
    script = _copy_plugin(root, _BROKEN) if _BROKEN else SCRIPT
    project = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "reproduce cwd")
    proc = _gate(script, cwd, "--reproduce", "--project-root", str(project))
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(script, "reproduce", project)
    legacy = _legacy(out)
    ok = (proc.returncode == 2 and len(cmds) == 1
          and cmds[0] == expected
          and "--reproduce" in cmds[0]
          and RECORD_PLACEHOLDER in cmds[0]
          and "--project-root" in cmds[0]
          and not legacy and "usage:" not in out
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_exact_gate_record(root):
    script = _copy_plugin(root, _BROKEN) if _BROKEN else SCRIPT
    cwd = (pathlib.Path(root) / "third it's project").resolve()
    cwd.mkdir(parents=True, exist_ok=True)
    proc = _gate(script, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(script, "gate", cwd)
    legacy = _legacy(out)
    ok = (proc.returncode == 2 and len(cmds) == 1
          and cmds[0] == expected
          and RECORD_PLACEHOLDER in cmds[0]
          and RUN_PLACEHOLDER in cmds[0]
          and "--project-root" in cmds[0]
          and not legacy and "usage:" not in out
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_exact_gate_run(root):
    script = _copy_plugin(root, _BROKEN) if _BROKEN else SCRIPT
    project = (pathlib.Path(root) / "fourth it's project").resolve()
    cwd = _cwd(root, "run cwd")
    record = _seed_record(project)
    proc = _gate(script, cwd, "--record", str(record),
                 "--project-root", str(project))
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(script, "run", project, record=record)
    legacy = _legacy(out)
    ok = (proc.returncode == 2 and len(cmds) == 1
          and cmds[0] == expected
          and RUN_PLACEHOLDER in cmds[0]
          and shlex.quote(str(record.resolve())) in cmds[0]
          and "--project-root" in cmds[0]
          and not legacy and "usage:" not in out
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_printed(root):
    script = _copy_plugin(root, _BROKEN) if _BROKEN else SCRIPT
    project = (pathlib.Path(root) / "exec it's project").resolve()
    cwd = _cwd(root, "exec cwd")
    draft = _seed_record(project, "docs/experiments/E-066.md", DRAFT_RECORD)
    repro = _seed_record(project, "docs/experiments/E-001 it's.md", REPRO_RECORD)
    verify_proc = _gate(script, cwd, "--verify", "--project-root", str(project))
    repro_proc = _gate(script, cwd, "--reproduce", "--project-root", str(project))
    run_proc = _gate(script, cwd, "--record", str(draft),
                     "--project-root", str(project))
    cmds = _commands(verify_proc.stdout + verify_proc.stderr)
    repro_cmds = _commands(repro_proc.stdout + repro_proc.stderr)
    run_cmds = _commands(run_proc.stdout + run_proc.stderr)
    if len(cmds) != 1 or len(repro_cmds) != 1 or len(run_cmds) != 1:
        return False, (f"verify={cmds!r} reproduce={repro_cmds!r} "
                       f"run={run_cmds!r}")
    call_cwd = _cwd(root, "other call cwd")
    v = _run_printed(cmds[0], call_cwd, {
        "<absolute experiment record .md>": str(draft),
    })
    v_out = v.stdout + v.stderr
    r = _run_printed(repro_cmds[0], call_cwd, {
        "<absolute experiment record .md>": str(repro),
    })
    r_out = r.stdout + r.stderr
    g = _run_printed(run_cmds[0], call_cwd, {
        "<measurement command>": "python3 -c \"print('metric_accuracy=1.00 (1/1)')\"",
    })
    g_out = g.stdout + g.stderr
    ok = (v.returncode == 1 and "undecided" in v_out and str(draft) in v_out
          and r.returncode == 0 and "REPRODUCED" in r_out
          and "`" not in r_out
          and g.returncode == 2 and "record missing 'Planned Files'" not in g_out
          and "missing" in g_out and "usage:" not in g_out
          and not list(call_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"verify_rc={v.returncode} verify_undecided={'undecided' in v_out} "
                f"reproduce_rc={r.returncode} reproduced={'REPRODUCED' in r_out} "
                f"gate_rc={g.returncode} gate_out={g_out[:120]!r} "
                f"cwd_empty={not list(call_cwd.iterdir())}")


def _probe_copied_plugin_and_source(root):
    plugin_script = _copy_plugin(root, _BROKEN)
    project = (pathlib.Path(root) / "copied it's project").resolve()
    cwd = _cwd(root, "copied cwd")
    proc = _gate(plugin_script, cwd, "--verify", "--project-root", str(project))
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(plugin_script, "verify", project)
    if len(cmds) != 1:
        return False, f"rc={proc.returncode} cmds={cmds!r} out={out!r}"
    call_cwd = _cwd(root, "another copied cwd")
    draft = _seed_record(project, "docs/experiments/E-066 it's.md")
    executed = _run_printed(cmds[0], call_cwd, {
        "<absolute experiment record .md>": str(draft),
    })
    exec_out = executed.stdout + executed.stderr
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = not any(phrase in source for phrase in LEGACY_SOURCE)
    helpers = all(token in source for token in (
        "def _gate_cli_missing_command(",
        "_gate_cli_missing_command('verify'",
        "_gate_cli_missing_command('reproduce'",
        "_gate_cli_missing_command('gate'",
        "_gate_cli_missing_command('run'",
    ))
    clean = _gate(plugin_script, cwd, "--check-secret")
    clean_out = clean.stdout + clean.stderr
    ok = (proc.returncode == 2 and cmds[0] == expected
          and str(plugin_script.resolve()) in shlex.split(cmds[0])
          and executed.returncode == 1 and "undecided" in exec_out
          and str(draft) in exec_out
          and clean.returncode == 0 and "`" not in clean_out
          and "python3" not in clean_out
          and legacy_absent and helpers
          and not list(call_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"refusal_rc={proc.returncode} cmd_exact={cmds[0] == expected} "
                f"exec_rc={executed.returncode} "
                f"clean_cmd_free={'`' not in clean_out and 'python3' not in clean_out} "
                f"legacy_absent={legacy_absent} helpers={helpers} "
                f"cwd_empty={not list(call_cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _copy_plugin(root, _BROKEN) if _BROKEN else SCRIPT
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    first = _gate(script, cwd, "--verify", "--project-root", str(project_a))
    second = _gate(script, cwd, "--verify", "--project-root", str(project_a))
    third = _gate(script, cwd, "--verify", "--project-root", str(project_b))
    first_out = first.stdout + first.stderr
    second_out = second.stdout + second.stderr
    third_out = third.stdout + third.stderr
    cmd_a = _commands(first_out)
    cmd_b = _commands(third_out)
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    script_path = str(script.resolve())
    root_a = str(project_a.resolve())
    root_b = str(project_b.resolve())
    isolated = (script_path in tokens_a and script_path in tokens_b
                and root_a in tokens_a and root_b in tokens_b
                and root_a not in tokens_b and root_b not in tokens_a)
    ok = (first.returncode == second.returncode == third.returncode == 2
          and first_out == second_out
          and first_out != third_out
          and isolated
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first_out == second_out} "
                f"differs={first_out != third_out} isolated={isolated} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_verify,
    _probe_exact_reproduce,
    _probe_exact_gate_record,
    _probe_exact_gate_run,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e498-gate-cli-"))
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
    print("gate_cli_missing_arg_remedy_quoting_root_anchoring_accuracy="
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
