#!/usr/bin/env python3
"""bench_create_record_gate_hint_root_anchoring — does create-record's next hint give runnable rooted gate commands?

    python3 scripts/bench/bench_create_record_gate_hint_root_anchoring.py --samples docs/experiments/E-449/raw/samples.jsonl
    python3 scripts/bench/bench_create_record_gate_hint_root_anchoring.py --broken   # rule-7 control

Probes:
  1. an experiment draft prints an anchored, rooted preview command naming the exact record, the measurement placeholder and --dry-run
  2. a contract draft prints the same anchored, rooted preview and verify commands naming its exact record
  3. the printed preview command runs the gate from another cwd, clears the draft format without writing a decision, and leaves the caller cwd empty
  4. dropping --dry-run from the printed command writes a genuine APPROVED decision in the diagnosed record, and the printed verify command confirms it from another cwd
  5. relative --project-root from inside the project and absolute --project-root from elsewhere both print the absolute resolved root and record path
  6. non-gate kinds (ir, sp, pr) print no gate command and no run_experiment mention
  7. a refused duplicate create prints the existing-path error with --force guidance and no gate hint, preserves the record, and a --force overwrite prints the hint again
  8. preserved invariant: the generated record keeps its schema marker and --check stays command-free

`--broken` runs a copy of create-record.py with the next-hint block reverted
to the pre-fix bare "run the gate with --dry-run, then --run" line.

The metric is `create_record_gate_hint_root_anchoring_accuracy`.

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
MEASUREMENT = "echo 'create_record_gate_hint_root_anchoring_accuracy=1.00 (1/1)'"

THRESHOLD = "create_record_gate_hint_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "an experiment draft prints an anchored, rooted preview command naming the exact record, the measurement placeholder and --dry-run",
    "a contract draft prints the same anchored, rooted preview and verify commands naming its exact record",
    "the printed preview command runs the gate from another cwd, clears the draft format without writing a decision, and leaves the caller cwd empty",
    "dropping --dry-run from the printed command writes a genuine APPROVED decision in the diagnosed record, and the printed verify command confirms it from another cwd",
    "relative --project-root from inside the project and absolute --project-root from elsewhere both print the absolute resolved root and record path",
    "non-gate kinds (ir, sp, pr) print no gate command and no run_experiment mention",
    "a refused duplicate create prints the existing-path error with --force guidance and no gate hint, preserves the record, and a --force overwrite prints the hint again",
    "preserved invariant: the generated record keeps its schema marker and --check stays command-free",
)

_BROKEN = False
_OLD_NEXT = (
    '    if kind in ("experiment", "contract"):\n'
    '        print(f"next: preview with `{gate_next_command(root, out)}`, then "\n'
    '              f"drop --dry-run to write the decision (verify later with "\n'
    '              f"`{gate_verify_command(root, out)}`)")\n'
)
_BAD_NEXT = (
    '    if kind in ("experiment", "contract"):\n'
    '        print("next: run the gate with --dry-run, then --run (the gate writes the decision)")\n'
)


def _script_for(root) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPT
    plugin = pathlib.Path(root) / "plugin_copy"
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    assert _OLD_NEXT in text, "create-record next-hint block changed; update the bench control"
    text = text.replace(_OLD_NEXT, _BAD_NEXT, 1)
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


def _create(script: pathlib.Path, project, cwd, *, kind="experiment",
            rid="E-901", topic="demo", project_root_arg=None, extra=()) -> dict:
    root_arg = (str(project) if project_root_arg is None
                else project_root_arg)
    argv = [sys.executable, str(script), "--project-root", root_arg,
            "--kind", kind, "--id", rid, "--title", topic]
    if kind in ("experiment", "contract"):
        argv += ["--theory", "closed input set",
                 "--hypothesis", f'H-901: "create_record_gate_hint_root_anchoring_accuracy >= 1.0"',
                 "--metrics", "create_record_gate_hint_root_anchoring_accuracy >= 1.0",
                 "--design", "run the bench",
                 "--scope", "src/**", "--lineage", "none",
                 "--raw-samples", f"docs/experiments/{rid}/raw/samples.jsonl"]
    if kind == "contract":
        argv += ["--census", "the eight probes enumerate the closed set"]
    if kind == "ir":
        argv += ["--field", "Research inputs=E-901",
                 "--field", "Success criteria=the hint is runnable",
                 "--field", "Decision=READY", "--field", "Next step=sprint planning"]
    if kind == "sp":
        argv += ["--field", "Date=2026-12-22", "--field", "Status=planned",
                 "--field", "Readiness input=IR-001",
                 "--field", "Sprint goal=demo",
                 "--field", "Stories=S-1"]
    if kind == "pr":
        argv += ["--field", "Date=2026-12-22", "--field", "Status=preparing",
                 "--field", "Release type=minor",
                 "--field", "Version=v1.0.0",
                 "--field", "Stories=S-1"]
    argv += list(extra)
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout, "err": proc.stderr}


def _preview_commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 \S+run_experiment\.py --record \S+ --run \"<measurement command>\" "
        r"--project-root \S+ --dry-run)`", text)]


def _verify_commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 \S+run_experiment\.py --verify --record \S+ "
        r"--project-root \S+)`", text)]


def _anchored(command: str, root, *needles: str) -> bool:
    return (bool(command)
            and command.startswith("python3 " + str(GATE) + " ")
            and f" --project-root {root}" in command
            and all(n in command for n in needles))


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env())
    return {"rc": proc.returncode, "out": proc.stdout, "err": proc.stderr}


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _samples_file(project, rid="E-901") -> pathlib.Path:
    path = pathlib.Path(project) / "docs" / "experiments" / rid / "raw" / "samples.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"check": "fixture", "ok": True,
                                "impl": "product"}) + "\n",
                    encoding="utf-8")
    return path


def _probe_experiment_hint(root):
    script = _script_for(root)
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    res = _create(script, project, cwd)
    preview = _preview_commands(res["out"])
    verify = _verify_commands(res["out"])
    record = project / "docs" / "experiments" / "E-901.md"
    command = preview[0] if len(preview) == 1 else ""
    vcommand = verify[0] if len(verify) == 1 else ""
    ok = (res["rc"] == 0
          and _anchored(command, project, f"--record {record} ",
                        '--run "<measurement command>"', "--dry-run")
          and _anchored(vcommand, project, "--verify", f"--record {record}")
          and "run the gate with --dry-run" not in res["out"]
          and "python3 skills/" not in res["out"]
          and not list(cwd.iterdir()))
    return ok, f"rc={res['rc']} out={res['out']!r} err={res['err']!r}"


def _probe_contract_hint(root):
    script = _script_for(root)
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    res = _create(script, project, cwd, kind="contract", rid="E-902")
    preview = _preview_commands(res["out"])
    verify = _verify_commands(res["out"])
    record = project / "docs" / "experiments" / "E-902.md"
    command = preview[0] if len(preview) == 1 else ""
    vcommand = verify[0] if len(verify) == 1 else ""
    ok = (res["rc"] == 0
          and _anchored(command, project, f"--record {record} ",
                        '--run "<measurement command>"', "--dry-run")
          and _anchored(vcommand, project, "--verify", f"--record {record}")
          and "run the gate with --dry-run" not in res["out"]
          and "python3 skills/" not in res["out"])
    return ok, f"rc={res['rc']} out={res['out']!r} err={res['err']!r}"


def _probe_preview_runs_elsewhere(root):
    script = _script_for(root)
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    res = _create(script, project, cwd)
    preview = _preview_commands(res["out"])
    record = project / "docs" / "experiments" / "E-901.md"
    command = preview[0] if len(preview) == 1 else ""
    _samples_file(project)
    concrete = command.replace('"<measurement command>"', f'"{MEASUREMENT}"')
    proc = _run(concrete, cwd) if command else {"rc": -1, "out": "", "err": ""}
    text = record.read_text(encoding="utf-8") if record.is_file() else ""
    ok = (bool(command) and proc["rc"] == 0
          and "NO CHANGES WRITTEN" in proc["out"]
          and "- **Decision:** <gate writes>" in text
          and "GATE-OK" not in text
          and not list(cwd.iterdir()))
    return ok, f"command={command!r} rc={proc['rc']} out={proc['out']!r} err={proc['err']!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_decision_and_verify_run_elsewhere(root):
    script = _script_for(root)
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    res = _create(script, project, cwd, kind="contract", rid="E-907",
                  extra=["--census", (
                      "the eight probes enumerate the closed set of gate-hint "
                      "surfaces, so every case is a deterministic input")])
    preview = _preview_commands(res["out"])
    verify = _verify_commands(res["out"])
    record = project / "docs" / "experiments" / "E-907.md"
    command = preview[0] if len(preview) == 1 else ""
    vcommand = verify[0] if len(verify) == 1 else ""
    _samples_file(project, "E-907")
    concrete = command.replace('"<measurement command>"', f'"{MEASUREMENT}"')
    decide = concrete.replace(" --dry-run", "")
    proc = _run(decide, cwd) if command else {"rc": -1, "out": "", "err": ""}
    text = record.read_text(encoding="utf-8") if record.is_file() else ""
    check = _run(vcommand, cwd) if vcommand else {"rc": -1, "out": "", "err": ""}
    ok = (bool(command) and " --dry-run" in command and proc["rc"] == 0
          and "DECISION: APPROVED" in proc["out"]
          and "- **Decision:**" in text and "APPROVED" in text
          and "GATE-OK-E-907-" in text
          and bool(vcommand) and check["rc"] == 0
          and "VERIFIED" in check["out"]
          and not list(cwd.iterdir()))
    return ok, f"command={concrete!r} rc={proc['rc']} out={proc['out']!r} text_decision={[l for l in text.splitlines() if 'Decision' in l or 'Gate' in l]} verify_rc={check['rc']} verify_out={check['out']!r}"


def _probe_relative_and_absolute_root(root):
    script = _script_for(root)
    project = pathlib.Path(root) / "project"
    project.mkdir()
    inside = _cwd_of(project)
    rel = _create(script, project, inside, rid="E-903",
                  project_root_arg="..")
    rel_preview = _preview_commands(rel["out"])
    rel_verify = _verify_commands(rel["out"])
    rel_record = project / "docs" / "experiments" / "E-903.md"
    elsewhere = _cwd_of(root)
    absolute = _create(script, project, elsewhere, rid="E-904",
                       project_root_arg=str(project))
    abs_preview = _preview_commands(absolute["out"])
    abs_verify = _verify_commands(absolute["out"])
    abs_record = project / "docs" / "experiments" / "E-904.md"
    ok = (rel["rc"] == 0 and absolute["rc"] == 0
          and len(rel_preview) == 1 and len(rel_verify) == 1
          and len(abs_preview) == 1 and len(abs_verify) == 1
          and _anchored(rel_preview[0], project, f"--record {rel_record} ")
          and _anchored(rel_verify[0], project, f"--record {rel_record}")
          and _anchored(abs_preview[0], project, f"--record {abs_record} ")
          and _anchored(abs_verify[0], project, f"--record {abs_record}")
          and " --project-root .." not in rel["out"]
          and " --project-root ." not in rel["out"])
    return ok, f"rel={rel['out']!r} abs={absolute['out']!r}"


def _probe_non_gate_kinds(root):
    script = _script_for(root)
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    outputs = []
    for kind, rid in (("ir", "IR-001"), ("sp", "SP-001"), ("pr", "PR-001")):
        res = _create(script, project, cwd, kind=kind, rid=rid)
        outputs.append((kind, res["rc"], res["out"], res["err"]))
    ok = (all(rc == 0 for _, rc, _, _ in outputs)
          and all("created " in out and "run_experiment" not in out
                  and "next:" not in out and not _preview_commands(out)
                  for _, _, out, _ in outputs))
    return ok, f"outputs={outputs!r}"


def _probe_duplicate_and_force(root):
    script = _script_for(root)
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    first = _create(script, project, cwd, rid="E-905")
    record = project / "docs" / "experiments" / "E-905.md"
    before = record.read_text(encoding="utf-8") if record.is_file() else ""
    dup = _create(script, project, cwd, rid="E-905")
    after = record.read_text(encoding="utf-8") if record.is_file() else ""
    forced = _create(script, project, cwd, rid="E-905", extra=["--force"])
    preview = _preview_commands(forced["out"])
    ok = (first["rc"] == 0 and dup["rc"] == 2
          and "already exists" in dup["err"] and "--force" in dup["err"]
          and not _preview_commands(dup["out"])
          and "run_experiment" not in dup["out"]
          and before == after
          and forced["rc"] == 0 and len(preview) == 1
          and _anchored(preview[0], project, f"--record {record} "))
    return ok, f"first={first['rc']} dup={dup['rc']} dup_err={dup['err']!r} forced={forced['rc']} forced_out={forced['out']!r}"


def _probe_check_preserved(root):
    script = _script_for(root)
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    res = _create(script, project, cwd, rid="E-906")
    record = project / "docs" / "experiments" / "E-906.md"
    text = record.read_text(encoding="utf-8") if record.is_file() else ""
    check = subprocess.run(
        [sys.executable, str(script), "--check", str(record)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    ok = (res["rc"] == 0
          and "- **Record Schema:** metodoloji.record/v1" in text
          and check.returncode == 0
          and "OK:" in check.stdout
          and "run_experiment" not in check.stdout
          and "next:" not in check.stdout
          and not list(cwd.iterdir()))
    return ok, f"rc={res['rc']} check_rc={check.returncode} check_out={check.stdout!r}"


PROBES = (
    _probe_experiment_hint,
    _probe_contract_hint,
    _probe_preview_runs_elsewhere,
    _probe_decision_and_verify_run_elsewhere,
    _probe_relative_and_absolute_root,
    _probe_non_gate_kinds,
    _probe_duplicate_and_force,
    _probe_check_preserved,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="cr-gate-hint-"))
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
    print(f"create_record_gate_hint_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
