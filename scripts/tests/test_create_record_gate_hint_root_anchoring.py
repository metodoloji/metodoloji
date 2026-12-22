"""E-449: create-record's next hint names runnable rooted gate commands.

The bench `scripts/bench/bench_create_record_gate_hint_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = PLUGIN / "scripts" / "create-record.py"
GATE = PLUGIN / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
GATE_KEY = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
MEASUREMENT = "echo 'create_record_gate_hint_root_anchoring_accuracy=1.00 (1/1)'"


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_GATE_KEY": GATE_KEY,
           "METODOLOJI_NO_BLACKBOARD": "1"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _create(project, cwd, *, kind="experiment", rid="E-901",
            project_root_arg=None, extra=()) -> subprocess.CompletedProcess:
    root_arg = str(project) if project_root_arg is None else project_root_arg
    argv = [sys.executable, str(SCRIPT), "--project-root", root_arg,
            "--kind", kind, "--id", rid, "--title", "demo"]
    if kind in ("experiment", "contract"):
        argv += ["--theory", "closed input set",
                 "--hypothesis", 'H-901: "create_record_gate_hint_root_anchoring_accuracy >= 1.0"',
                 "--metrics", "create_record_gate_hint_root_anchoring_accuracy >= 1.0",
                 "--design", "run the bench", "--scope", "src/**",
                 "--lineage", "none",
                 "--raw-samples", f"docs/experiments/{rid}/raw/samples.jsonl"]
    if kind == "contract":
        argv += ["--census", (
            "the eight probes enumerate the closed set of gate-hint surfaces, "
            "so every case is a deterministic input")]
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


def _preview(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 \S+run_experiment\.py --record \S+ --run "
        r"\"<measurement command>\" --project-root \S+ --dry-run)`", text)]


def _verify(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 \S+run_experiment\.py --verify --record \S+ "
        r"--project-root \S+)`", text)]


def _samples(project, rid="E-901") -> None:
    path = project / "docs" / "experiments" / rid / "raw" / "samples.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"check": "fixture", "ok": True,
                                "impl": "product"}) + "\n", encoding="utf-8")


def _run(command: str, cwd) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())


def test_draft_prints_anchored_rooted_preview_and_verify_commands(tmp_path):
    project = tmp_path / "project"
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    for kind, rid in (("experiment", "E-901"), ("contract", "E-902")):
        res = _create(project, cwd, kind=kind, rid=rid)
        assert res.returncode == 0, res.stderr
        record = project / "docs" / "experiments" / f"{rid}.md"
        preview = _preview(res.stdout)
        verify = _verify(res.stdout)
        assert len(preview) == 1 and len(verify) == 1, res.stdout
        assert preview[0].startswith("python3 " + str(GATE) + " ")
        assert preview[0].endswith(f"--project-root {project} --dry-run")
        assert f"--record {record} " in preview[0]
        assert verify[0].startswith("python3 " + str(GATE) + " ")
        assert verify[0].endswith(f"--project-root {project}")
        assert "run the gate with --dry-run" not in res.stdout
        assert not list(cwd.iterdir())


def test_relative_root_is_resolved_and_non_gate_kinds_stay_quiet(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    inside = project / "elsewhere"
    inside.mkdir()
    rel = _create(project, inside, rid="E-903", project_root_arg="..")
    assert rel.returncode == 0, rel.stderr
    preview = _preview(rel.stdout)
    assert len(preview) == 1
    assert f"--project-root {project} --dry-run" in preview[0]
    assert " --project-root .." not in rel.stdout

    for kind, rid in (("ir", "IR-001"), ("sp", "SP-001"), ("pr", "PR-001")):
        res = _create(project, inside, kind=kind, rid=rid)
        assert res.returncode == 0, res.stderr
        assert "run_experiment" not in res.stdout and "next:" not in res.stdout


def test_printed_preview_decision_and_verify_run_from_elsewhere(tmp_path):
    project = tmp_path / "project"
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    res = _create(project, cwd)
    command = _preview(res.stdout)[0]
    _samples(project)
    dry = _run(command.replace('"<measurement command>"', f'"{MEASUREMENT}"'), cwd)
    record = project / "docs" / "experiments" / "E-901.md"
    assert dry.returncode == 0 and "NO CHANGES WRITTEN" in dry.stdout
    assert "- **Decision:** <gate writes>" in record.read_text(encoding="utf-8")

    contract = _create(project, cwd, kind="contract", rid="E-907")
    ccommand = _preview(contract.stdout)[0]
    vcommand = _verify(contract.stdout)[0]
    _samples(project, "E-907")
    concrete = ccommand.replace('"<measurement command>"', f'"{MEASUREMENT}"')
    decide = _run(concrete.replace(" --dry-run", ""), cwd)
    assert decide.returncode == 0 and "DECISION: APPROVED" in decide.stdout
    text = (project / "docs" / "experiments" / "E-907.md").read_text(encoding="utf-8")
    assert "GATE-OK-E-907-" in text
    verify = _run(vcommand, cwd)
    assert verify.returncode == 0 and "VERIFIED" in verify.stdout
    assert not list(cwd.iterdir())


def test_duplicate_create_has_no_hint_and_force_prints_it(tmp_path):
    project = tmp_path / "project"
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    assert _create(project, cwd, rid="E-905").returncode == 0
    record = project / "docs" / "experiments" / "E-905.md"
    before = record.read_text(encoding="utf-8")
    dup = _create(project, cwd, rid="E-905")
    assert dup.returncode == 2 and "already exists" in dup.stderr
    assert "--force" in dup.stderr
    assert not _preview(dup.stdout) and "run_experiment" not in dup.stdout
    assert record.read_text(encoding="utf-8") == before
    forced = _create(project, cwd, rid="E-905", extra=["--force"])
    assert forced.returncode == 0 and len(_preview(forced.stdout)) == 1
    check = subprocess.run([sys.executable, str(SCRIPT), "--check", str(record)],
                           capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    assert check.returncode == 0 and "OK:" in check.stdout
    assert "run_experiment" not in check.stdout and "next:" not in check.stdout
