#!/usr/bin/env python3
"""bench_create_record_gate_hint_quoting_root_anchoring — do create-record's gate hints quote anchored paths?

    python3 scripts/bench/bench_create_record_gate_hint_quoting_root_anchoring.py --samples docs/experiments/E-479/raw/samples.jsonl
    python3 scripts/bench/bench_create_record_gate_hint_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. an experiment draft in a spaced/apostrophe project prints exact shlex-quoted anchored preview and verify commands preserving the measurement placeholder, with the caller cwd empty
  2. a contract draft in a spaced/apostrophe project prints the same exact quoted preview and verify commands for its own record
  3. executing the printed preview command from another spaced cwd clears the draft format without writing a decision and leaves the caller cwd empty
  4. dropping --dry-run from the printed preview writes a genuine APPROVED decision in the diagnosed record and the printed verify command confirms it from another spaced cwd
  5. relative and absolute --project-root both print quoted resolved commands while live source keeps shlex.quote in both gate helpers and non-gate kinds stay gate-command-free
  6. repeated drafts across two spaced/apostrophe roots are byte-identical, anchor each command at its own quoted record and root, and leave caller cwds empty

`--broken` runs a copy of create-record.py whose gate hint helpers are reverted
to raw unquoted string joins.

The metric is `create_record_gate_hint_quoting_root_anchoring_accuracy`.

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
GATE = ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
GATE_KEY = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
MEASUREMENT = ("echo create_record_gate_hint_quoting_root_anchoring_accuracy="
               "1.00 \'(1/1)\'")

THRESHOLD = "create_record_gate_hint_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "an experiment draft in a spaced/apostrophe project prints exact shlex-quoted anchored preview and verify commands preserving the measurement placeholder, with the caller cwd empty",
    "a contract draft in a spaced/apostrophe project prints the same exact quoted preview and verify commands for its own record",
    "executing the printed preview command from another spaced cwd clears the draft format without writing a decision and leaves the caller cwd empty",
    "dropping --dry-run from the printed preview writes a genuine APPROVED decision in the diagnosed record and the printed verify command confirms it from another spaced cwd",
    "relative and absolute --project-root both print quoted resolved commands while live source keeps shlex.quote in both gate helpers and non-gate kinds stay gate-command-free",
    "repeated drafts across two spaced/apostrophe roots are byte-identical, anchor each command at its own quoted record and root, and leave caller cwds empty",
)

LEGACY_SOURCE = (
    '"python3", str(gate), "--record", str(record_path)',
    '"python3", str(gate), "--verify", "--record", str(record_path)',
)

_BROKEN = False

_OLD_HELPERS_RE = re.compile(
    r"def gate_next_command\(.*?(?=\n# The engine carries)", re.S)


def _unquoted_helpers() -> str:
    return (
        'def gate_next_command(root: pathlib.Path, record_path: pathlib.Path) -> str:\n'
        '    plugin_root = pathlib.Path(__file__).resolve().parent.parent\n'
        '    gate = plugin_root.joinpath(*GATE_SCRIPT_REL)\n'
        '    return " ".join([\n'
        '        "python3", str(gate), "--record", str(record_path),\n'
        '        "--run", \'"<measurement command>"\',\n'
        '        "--project-root", str(root), "--dry-run"])\n\n\n'
        'def gate_verify_command(root: pathlib.Path, record_path: pathlib.Path) -> str:\n'
        '    plugin_root = pathlib.Path(__file__).resolve().parent.parent\n'
        '    gate = plugin_root.joinpath(*GATE_SCRIPT_REL)\n'
        '    return " ".join([\n'
        '        "python3", str(gate), "--verify", "--record", str(record_path),\n'
        '        "--project-root", str(root)])\n\n\n')


def _script_for(root) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPT
    plugin = pathlib.Path(root) / "plugin copy it's"
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    text, count = _OLD_HELPERS_RE.subn(_unquoted_helpers(), text, count=1)
    if count != 1:
        raise AssertionError("create-record gate helpers changed; update the bench control")
    target = scripts / "create-record.py"
    target.write_text(text, encoding="utf-8")
    for name in ("hooks", "skills"):
        link = plugin / name
        if not link.exists():
            link.symlink_to(ROOT / name)
    return target


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_GATE_KEY": GATE_KEY,
           "METODOLOJI_NO_BLACKBOARD": "1"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _record_for(project, rid: str) -> pathlib.Path:
    return pathlib.Path(project) / "docs" / "experiments" / f"{rid}.md"


def _create(script: pathlib.Path, project, cwd, *, kind="experiment",
            rid="E-901", project_root_arg=None, extra=()) -> subprocess.CompletedProcess:
    root_arg = str(project) if project_root_arg is None else project_root_arg
    argv = [sys.executable, str(script), "--project-root", root_arg,
            "--kind", kind, "--id", rid, "--title", "demo"]
    if kind in ("experiment", "contract"):
        argv += ["--theory", "closed input set",
                 "--hypothesis",
                 'H-901: "create_record_gate_hint_quoting_root_anchoring_accuracy >= 1.0"',
                 "--metrics",
                 "create_record_gate_hint_quoting_root_anchoring_accuracy >= 1.0",
                 "--design", "run the bench",
                 "--scope", "src/**", "--lineage", "none",
                 "--raw-samples", f"docs/experiments/{rid}/raw/samples.jsonl"]
    if kind == "contract":
        argv += ["--census", "the six deterministic probes enumerate the closed set of gate hint quoting checks"]
    if kind == "ir":
        argv += ["--field", "Research inputs=E-901",
                 "--field", "Success criteria=runnable hint",
                 "--field", "Decision=READY",
                 "--field", "Next step=sprint planning"]
    if kind == "sp":
        argv += ["--field", "Date=2026-12-22", "--field", "Status=planned",
                 "--field", "Readiness input=IR-001",
                 "--field", "Sprint goal=demo", "--field", "Stories=S-1"]
    if kind == "pr":
        argv += ["--field", "Date=2026-12-22", "--field", "Status=preparing",
                 "--field", "Release type=minor", "--field", "Version=v1.0.0",
                 "--field", "Stories=S-1"]
    argv += list(extra)
    return subprocess.run(argv, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*run_experiment\.py[^`\n]*)`", text)]


def _expected_cmds(project: pathlib.Path, record: pathlib.Path) -> tuple[str, str]:
    preview = " ".join([
        "python3", shlex.quote(str(GATE)),
        "--record", shlex.quote(str(record.resolve())),
        "--run", '"<measurement command>"',
        "--project-root", shlex.quote(str(pathlib.Path(project).resolve())),
        "--dry-run"])
    verify = " ".join([
        "python3", shlex.quote(str(GATE)),
        "--verify", "--record", shlex.quote(str(record.resolve())),
        "--project-root", shlex.quote(str(pathlib.Path(project).resolve()))])
    return preview, verify


def _samples_file(project, rid="E-901") -> pathlib.Path:
    path = (pathlib.Path(project) / "docs" / "experiments" / rid
            / "raw" / "samples.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"check": "fixture", "ok": True,
                                "impl": "product"}) + "\n",
                    encoding="utf-8")
    return path


def _run(command: str, cwd) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())


def _probe_experiment(root):
    script = _script_for(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "first cwd")
    res = _create(script, project, cwd, rid="E-901")
    cmds = _commands(res.stdout)
    record = _record_for(project, "E-901")
    expected = list(_expected_cmds(project, record))
    ok = (res.returncode == 0
          and cmds == expected
          and '"<measurement command>"' in res.stdout
          and not list(cwd.iterdir()))
    return ok, (f"rc={res.returncode} cmds={cmds!r} expected={expected!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_contract(root):
    script = _script_for(root)
    project = (pathlib.Path(root) / "contract it's project").resolve()
    cwd = _cwd(root, "contract cwd")
    res = _create(script, project, cwd, kind="contract", rid="E-902")
    cmds = _commands(res.stdout)
    record = _record_for(project, "E-902")
    expected = list(_expected_cmds(project, record))
    ok = (res.returncode == 0 and cmds == expected
          and not list(cwd.iterdir()))
    return ok, (f"rc={res.returncode} cmds={cmds!r} expected={expected!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_preview_runs_elsewhere(root):
    script = _script_for(root)
    project = (pathlib.Path(root) / "preview it's project").resolve()
    cwd = _cwd(root, "create cwd")
    res = _create(script, project, cwd, rid="E-903")
    cmds = _commands(res.stdout)
    record = _record_for(project, "E-903")
    _samples_file(project, "E-903")
    command = next((c for c in cmds if c.endswith("--dry-run")), "")
    run_cwd = _cwd(root, "preview run cwd")
    if not command:
        return False, f"cmds={cmds!r}"
    concrete = command.replace('"<measurement command>"',
                               shlex.quote(MEASUREMENT))
    proc = _run(concrete, run_cwd)
    text = record.read_text(encoding="utf-8") if record.is_file() else ""
    ok = (proc.returncode == 0 and "NO CHANGES WRITTEN" in proc.stdout
          and "- **Decision:** <gate writes>" in text
          and "GATE-OK" not in text
          and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"command={command!r} rc={proc.returncode} "
                f"dry_run_banner={'NO CHANGES WRITTEN' in proc.stdout} "
                f"err={proc.stderr!r} "
                f"cwd_empty={not list(run_cwd.iterdir())}")


def _probe_decision_and_verify(root):
    script = _script_for(root)
    project = (pathlib.Path(root) / "decide it's project").resolve()
    cwd = _cwd(root, "decision create cwd")
    res = _create(script, project, cwd, kind="contract", rid="E-907")
    cmds = _commands(res.stdout)
    record = _record_for(project, "E-907")
    _samples_file(project, "E-907")
    preview = next((c for c in cmds if "--record" in c and c.endswith("--dry-run")), "")
    verify_cmd = next((c for c in cmds if " --verify " in c), "")
    if not preview or not verify_cmd:
        return False, f"cmds={cmds!r}"
    concrete = preview.replace('"<measurement command>"',
                               shlex.quote(MEASUREMENT))
    decide_cmd = concrete.replace(" --dry-run", "")
    run_cwd = _cwd(root, "decision run cwd")
    decide = _run(decide_cmd, run_cwd)
    text = record.read_text(encoding="utf-8") if record.is_file() else ""
    check = _run(verify_cmd, run_cwd)
    ok = (decide.returncode == 0
          and "DECISION: APPROVED" in decide.stdout
          and "- **Decision:**" in text and "APPROVED" in text
          and "GATE-OK-E-907-" in text
          and check.returncode == 0 and "VERIFIED" in check.stdout
          and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"decide_rc={decide.returncode} verify_rc={check.returncode} "
                f"verify_out={check.stdout!r} cwd_empty={not list(run_cwd.iterdir())}")


def _probe_relative_source_and_non_gate(root):
    script = _script_for(root)
    project = (pathlib.Path(root) / "relative it's project").resolve()
    project.mkdir(parents=True, exist_ok=True)
    inside = _cwd(project, "inside cwd")
    rel = _create(script, project, inside, rid="E-904",
                  project_root_arg="..")
    elsewhere = _cwd(root, "absolute cwd")
    absolute = _create(script, project, elsewhere, rid="E-905",
                       project_root_arg=str(project))
    rel_record = _record_for(project, "E-904")
    abs_record = _record_for(project, "E-905")
    expected_rel = list(_expected_cmds(project, rel_record))
    expected_abs = list(_expected_cmds(project, abs_record))
    quiet = []
    for kind, rid in (("ir", "IR-001"), ("sp", "SP-001"), ("pr", "PR-001")):
        res = _create(script, project, elsewhere, kind=kind, rid=rid)
        quiet.append(res.returncode == 0
                     and "run_experiment" not in res.stdout
                     and "next:" not in res.stdout)
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = not any(phrase in source for phrase in LEGACY_SOURCE)
    quoted = all(token in source for token in (
        'shlex.quote(str(gate))',
        'shlex.quote(str(record_path))',
        'shlex.quote(str(pathlib.Path(root).resolve()))'))
    ok = (rel.returncode == 0 and absolute.returncode == 0
          and _commands(rel.stdout) == expected_rel
          and _commands(absolute.stdout) == expected_abs
          and all(quiet) and legacy_absent and quoted
          and not list(inside.iterdir()) and not list(elsewhere.iterdir()))
    return ok, (f"rel={_commands(rel.stdout)!r} abs={_commands(absolute.stdout)!r} "
                f"expected_rel={expected_rel!r} quiet={quiet} "
                f"legacy_absent={legacy_absent} quoted={quoted}")


def _probe_two_roots_deterministic(root):
    script = _script_for(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    first = _create(script, project_a, cwd, rid="E-908", extra=["--force"])
    second = _create(script, project_a, cwd, rid="E-908", extra=["--force"])
    third = _create(script, project_b, cwd, rid="E-908", extra=["--force"])
    first_cmds = _commands(first.stdout)
    second_cmds = _commands(second.stdout)
    third_cmds = _commands(third.stdout)
    record_a = _record_for(project_a, "E-908")
    record_b = _record_for(project_b, "E-908")
    expected_a = list(_expected_cmds(project_a, record_a))
    expected_b = list(_expected_cmds(project_b, record_b))
    ok = (first.returncode == second.returncode == third.returncode == 0
          and first_cmds == second_cmds
          and third_cmds == expected_b
          and first_cmds == expected_a
          and first_cmds != third_cmds
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first_cmds == second_cmds} "
                f"differs={first_cmds != third_cmds} "
                f"isolated={first_cmds == expected_a and third_cmds == expected_b} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_experiment,
    _probe_contract,
    _probe_preview_runs_elsewhere,
    _probe_decision_and_verify,
    _probe_relative_source_and_non_gate,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e479-gate-hint-quote-"))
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
    print("create_record_gate_hint_quoting_root_anchoring_accuracy="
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
