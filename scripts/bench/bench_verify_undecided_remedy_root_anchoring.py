#!/usr/bin/env python3
"""bench_verify_undecided_remedy_root_anchoring — does --verify's undecided remedy run from another cwd?

    python3 scripts/bench/bench_verify_undecided_remedy_root_anchoring.py --samples docs/experiments/E-457/raw/samples.jsonl
    python3 scripts/bench/bench_verify_undecided_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. --verify on an undecided record names an anchored --record/--run/--project-root command with the resolved record and derived root
  2. an explicit --project-root overrides the derived root in the printed command (including a relative value)
  3. the printed command, with its measurement placeholder filled, decides the record from another cwd
  4. the decided record then verifies with VERIFIED and prints no gate command
  5. a REJECTED record verifies with its reason and prints no gate command
  6. a FORGED record prints no --run remedy, and the legacy bare 'Run the gate with --record and --run.' wording is gone
  7. repeated undecided verifies are deterministic, leave the record byte-identical, and keep the caller cwd empty
  8. a record outside docs/experiments falls back to its parent root and a path with spaces round-trips through the printed command

`--broken` monkeypatches the module's `_gate_run_command` helper to return
the pre-fix bare option spelling, restoring the non-runnable remedy.

The metric is `verify_undecided_remedy_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
GATE_KEY = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
METRIC = "verify_undecided_remedy_root_anchoring_accuracy"
MEASUREMENT = f"echo '{METRIC}=1.00 (8/8)'"
PLACEHOLDER = '"<measurement command>"'

THRESHOLD = "verify_undecided_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "--verify on an undecided record names an anchored --record/--run/--project-root command with the resolved record and derived root",
    "an explicit --project-root overrides the derived root in the printed command (including a relative value)",
    "the printed command, with its measurement placeholder filled, decides the record from another cwd",
    "the decided record then verifies with VERIFIED and prints no gate command",
    "a REJECTED record verifies with its reason and prints no gate command",
    "a FORGED record prints no --run remedy, and the legacy bare 'Run the gate with --record and --run.' wording is gone",
    "repeated undecided verifies are deterministic, leave the record byte-identical, and keep the caller cwd empty",
    "a record outside docs/experiments falls back to its parent root and a path with spaces round-trips through the printed command",
)

LEGACY = ("Run the gate with --record and --run.",
          "Run the gate with --record and --run")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(module, broken: bool) -> None:
    if broken:
        def fake(record_path, project_root=None):
            return "--record and --run"
        module._gate_run_command = fake


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1",
           "METODOLOJI_GATE_KEY": GATE_KEY}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _draft_record(project: pathlib.Path, rid: str = "E-901") -> pathlib.Path:
    record = project / "docs" / "experiments" / f"{rid}.md"
    record.parent.mkdir(parents=True, exist_ok=True)
    samples = record.parent / rid / "raw" / "samples.jsonl"
    samples.parent.mkdir(parents=True, exist_ok=True)
    samples.write_text("\n".join(
        json.dumps({"check": f"fixture-{i}", "ok": True, "impl": "product"})
        for i in range(8)) + "\n", encoding="utf-8")
    record.write_text(
        f"## Experiment: {rid} — undecided fixture\n\n"
        "- **Date:** 2026-12-22\n"
        "- **Status:** planned\n"
        "- **Record Kind:** contract\n"
        f"- **Theory:** fixture for {METRIC}\n"
        f'- **Hypothesis:** H-901: "{METRIC} == 1.0"\n'
        f"- **Measurement Metrics:** {METRIC} == 1.0\n"
        "- **Experiment Design:** run the measurement command\n"
        f"- **Code Scope:** docs/experiments/{rid}.md\n"
        "- **Lineage:** none\n"
        f"- **Raw Samples:** docs/experiments/{rid}/raw/samples.jsonl\n"
        "- **Measure:** categorical\n"
        "- **Census:** the eight fixture probes are the whole closed set\n"
        "- **Census:** the eight fixture probes are the whole closed set\n"
        "- **Decision:** <gate writes>\n"
        "- **Gate Evidence:** <gate writes>\n"
        "- **Record Schema:** metodoloji.record/v1\n\n"
        "## Implementation Plan (GRP)\n\n"
        f"- **Planned Files:** docs/experiments/{rid}.md\n"
        "- **Planned Tests:** —\n"
        "- **Known Gaps:** —\n"
        "- **Amendments:** none\n",
        encoding="utf-8")
    return record


def _call(module, argv: list[str], cwd) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old_argv = sys.argv
    old_cwd = os.getcwd()
    sys.argv = ["run_experiment.py", *argv]
    os.chdir(str(cwd))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = module.main()
            except SystemExit as exc:
                rc = 0 if exc.code is None else int(exc.code)
    finally:
        os.chdir(old_cwd)
        sys.argv = old_argv
    return rc, out.getvalue(), err.getvalue()


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*run_experiment\.py [^`\n]+?)`", text)]


def _anchored(command: str, record: pathlib.Path, root: pathlib.Path) -> bool:
    return (bool(command)
            and command.startswith("python3 " + shlex.quote(str(SCRIPT))
                                   + " --record ")
            and f" --record {shlex.quote(str(record))} " in command
            and f' --run {PLACEHOLDER} ' in command
            and command.endswith(
                f"--project-root {shlex.quote(str(root))}"))


def _first(text: str) -> str:
    commands = _commands(text)
    return commands[0] if len(commands) == 1 else ""


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _probe_undecided_command(root):
    module = _load(f"verify_undecided_{_BROKEN}")
    project = pathlib.Path(root) / "project"
    record = _draft_record(project)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--verify", "--record", str(record)], cwd)
    command = _first(out)
    ok = (rc == 1 and "undecided" in out
          and _anchored(command, record.resolve(), project.resolve())
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} command={command!r}"


def _probe_explicit_relative_root(root):
    project = pathlib.Path(root) / "project"
    record = _draft_record(project)
    cwd = project / "sub" / "elsewhere"
    cwd.mkdir(parents=True)
    module = _load(f"verify_explicit_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--verify", "--record", str(record),
                                  "--project-root", "../.."], cwd)
    command = _first(out)
    ok = (rc == 1 and _anchored(command, record.resolve(), project.resolve())
          and f"--project-root {shlex.quote(str(project.resolve()))}" in command
          and " --project-root ../.." not in command
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r}"


def _probe_remedy_decides(root):
    project = pathlib.Path(root) / "project"
    record = _draft_record(project)
    cwd = _cwd_of(root)
    module = _load(f"verify_decides_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc, out, _ = _call(module, ["--verify", "--record", str(record)], cwd)
    command = _first(out)
    concrete = command.replace(PLACEHOLDER, f'"{MEASUREMENT}"') if _anchored(
        command, record.resolve(), project.resolve()) else ""
    proc = _run(concrete, cwd) if concrete else {"rc": -1, "out": "", "err": ""}
    text = record.read_text(encoding="utf-8")
    ok = (rc == 1 and proc["rc"] == 0 and "APPROVED" in text
          and "GATE-OK-E-901-" in text and not list(cwd.iterdir()))
    return ok, f"rc={rc} run={proc!r} approved={'APPROVED' in text}"


def _probe_decided_verifies_quiet(root):
    project = pathlib.Path(root) / "project"
    record = _draft_record(project)
    cwd = _cwd_of(root)
    module = _load(f"verify_decided_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc, out, _ = _call(module, ["--verify", "--record", str(record)], cwd)
    command = _first(out)
    concrete = command.replace(PLACEHOLDER, f'"{MEASUREMENT}"') if command else ""
    if concrete:
        _run(concrete, cwd)
    verify = _run(" ".join(["python3", str(SCRIPT), "--verify", "--record",
                            str(record), "--project-root", str(project)]), cwd)
    ok = (rc == 1 and verify["rc"] == 0 and "VERIFIED" in verify["out"]
          and not _commands(verify["out"] + verify["err"])
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} verify={verify!r}"


def _probe_rejected_quiet(root):
    project = pathlib.Path(root) / "project"
    record = _draft_record(project)
    text = record.read_text(encoding="utf-8").replace(
        "- **Decision:** <gate writes>",
        "- **Decision:** REJECTED — H-901 failed")
    record.write_text(text, encoding="utf-8")
    cwd = _cwd_of(root)
    module = _load(f"verify_rejected_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--verify", "--record", str(record)], cwd)
    ok = (rc == 1 and "REJECTED (no code)" in out
          and "H-901 failed" in out
          and not _commands(out + err) and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r}"


def _probe_forged_and_legacy(root):
    project = pathlib.Path(root) / "project"
    forged = _draft_record(project, "E-902")
    text = forged.read_text(encoding="utf-8").replace(
        "- **Decision:** <gate writes>",
        "- **Decision:** APPROVED — H-901: measured=1.0 == threshold=1.0")
    forged.write_text(text, encoding="utf-8")
    undecided = _draft_record(project, "E-903")
    cwd = _cwd_of(root)
    module = _load(f"verify_forged_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc_f, out_f, err_f = _call(module, ["--verify", "--record", str(forged)], cwd)
    rc_u, out_u, err_u = _call(module, ["--verify", "--record", str(undecided)], cwd)
    legacy = [phrase for phrase in LEGACY if phrase in (out_u + err_u)]
    ok = (rc_f == 1 and "FORGED" in out_f and not _commands(out_f + err_f)
          and rc_u == 1 and "undecided" in out_u and not legacy
          and not list(cwd.iterdir()))
    return ok, f"forged=({rc_f},{out_f!r}) undecided_rc={rc_u} legacy={legacy!r}"


def _probe_deterministic(root):
    project = pathlib.Path(root) / "project"
    record = _draft_record(project)
    before = record.read_bytes()
    cwd = _cwd_of(root)
    module = _load(f"verify_deterministic_{_BROKEN}")
    _install_control(module, _BROKEN)
    first = _call(module, ["--verify", "--record", str(record)], cwd)
    second = _call(module, ["--verify", "--record", str(record)], cwd)
    ok = (first == second and first[0] == 1
          and record.read_bytes() == before and not list(cwd.iterdir()))
    return ok, f"deterministic={first == second} rc={first[0]} unchanged={record.read_bytes() == before}"


def _probe_outside_and_spaces(root):
    project = pathlib.Path(root) / "my project"
    record = _draft_record(project)
    cwd = _cwd_of(root)
    module = _load(f"verify_spaces_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--verify", "--record", str(record)], cwd)
    command = _first(out)
    concrete = command.replace(PLACEHOLDER, f'"{MEASUREMENT}"') if _anchored(
        command, record.resolve(), project.resolve()) else ""
    proc = _run(concrete, cwd) if concrete else {"rc": -1, "out": "", "err": ""}

    loose = pathlib.Path(root) / "loose" / "E-904.md"
    loose.parent.mkdir(parents=True, exist_ok=True)
    loose.write_text(_draft_record(project, "E-904").read_text(encoding="utf-8"),
                     encoding="utf-8")
    rc_l, out_l, err_l = _call(module, ["--verify", "--record", str(loose)], cwd)
    loose_cmd = _first(out_l)
    ok = (rc == 1 and proc["rc"] == 0 and "APPROVED" in record.read_text(encoding="utf-8")
          and "my project" in command
          and rc_l == 1 and _anchored(loose_cmd, loose.resolve(), loose.parent.resolve())
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} run={proc['rc']} command={command!r} loose_cmd={loose_cmd!r}"


PROBES = (
    _probe_undecided_command,
    _probe_explicit_relative_root,
    _probe_remedy_decides,
    _probe_decided_verifies_quiet,
    _probe_rejected_quiet,
    _probe_forged_and_legacy,
    _probe_deterministic,
    _probe_outside_and_spaces,
)


_BROKEN = False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="verify-remedy-"))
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
    print(f"verify_undecided_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
