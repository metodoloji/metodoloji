"""E-457: --verify's undecided remedy names a runnable anchored gate command.

The bench `scripts/bench/bench_verify_undecided_remedy_root_anchoring.py` is
the measured contract; these tests pin the same rule on the live CLI.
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
SCRIPT = PLUGIN / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
GATE_KEY = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
METRIC = "verify_undecided_remedy_root_anchoring_accuracy"
MEASUREMENT = f"echo '{METRIC}=1.00 (8/8)'"


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1",
           "METODOLOJI_GATE_KEY": GATE_KEY}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _draft(project: pathlib.Path, rid: str = "E-901") -> pathlib.Path:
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


def _cli(args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*run_experiment\.py [^`\n]+?)`", text)]


def test_undecided_remedy_is_anchored_rooted_and_runs_from_elsewhere(tmp_path):
    project = tmp_path / "my project"
    record = _draft(project)
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    before = record.read_bytes()
    res = _cli(["--verify", "--record", str(record)], cwd)
    assert res.returncode == 1 and "undecided" in res.stdout
    assert record.read_bytes() == before
    assert "Run the gate with --record and --run." not in res.stdout
    commands = _commands(res.stdout)
    assert len(commands) == 1, res.stdout
    command = commands[0]
    assert command.startswith("python3 " + shlex.quote(str(SCRIPT)) + " --record ")
    assert f" --record {shlex.quote(str(record.resolve()))} " in command
    assert ' --run "<measurement command>" ' in command
    assert command.endswith(f"--project-root {shlex.quote(str(project.resolve()))}")

    concrete = command.replace('"<measurement command>"', f'"{MEASUREMENT}"')
    run = subprocess.run(shlex.split(concrete), capture_output=True, text=True,
                         timeout=120, stdin=subprocess.DEVNULL,
                         cwd=str(cwd), env=_env())
    assert run.returncode == 0, run.stderr
    text = record.read_text(encoding="utf-8")
    assert "APPROVED" in text and "GATE-OK-E-901-" in text
    verify = _cli(["--verify", "--record", str(record)], cwd)
    assert verify.returncode == 0 and "VERIFIED" in verify.stdout
    assert not _commands(verify.stdout + verify.stderr)
    assert not list(cwd.iterdir())


def test_explicit_root_rejected_and_forged_outputs_stay_clean(tmp_path):
    project = tmp_path / "project"
    record = _draft(project)
    cwd = project / "sub"
    cwd.mkdir()
    explicit = _cli(["--verify", "--record", str(record),
                     "--project-root", ".."], cwd)
    command = _commands(explicit.stdout)[0]
    assert command.endswith(f"--project-root {shlex.quote(str(project.resolve()))}")
    assert " --project-root .." not in command

    rejected = _draft(project, "E-902")
    rejected.write_text(rejected.read_text(encoding="utf-8").replace(
        "- **Decision:** <gate writes>", "- **Decision:** REJECTED — failed"),
        encoding="utf-8")
    res = _cli(["--verify", "--record", str(rejected)], cwd)
    assert res.returncode == 1 and "REJECTED (no code)" in res.stdout
    assert not _commands(res.stdout + res.stderr)

    forged = _draft(project, "E-903")
    forged.write_text(forged.read_text(encoding="utf-8").replace(
        "- **Decision:** <gate writes>",
        "- **Decision:** APPROVED — H-901: measured=1.0 == threshold=1.0"),
        encoding="utf-8")
    bad = _cli(["--verify", "--record", str(forged)], cwd)
    assert bad.returncode == 1 and "FORGED" in bad.stdout
    assert not _commands(bad.stdout + bad.stderr)
    assert not list((tmp_path / "elsewhere").iterdir()
                    if (tmp_path / "elsewhere").exists() else [])
