"""E-453: create-record refusal remedies name runnable rooted commands.

The bench `scripts/bench/bench_create_record_refusal_remedy_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = PLUGIN / "scripts" / "create-record.py"
GATE = PLUGIN / "skills" / "research-experiment" / "scripts" / "run_experiment.py"


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _experiment_args(project, rid="E-901", title="demo") -> list[str]:
    return [
        "--project-root", str(project), "--kind", "experiment", "--id", rid,
        "--title", title, "--theory", "closed fixture",
        "--hypothesis", f'H-{rid.split("-")[-1]}: "x >= 0.90"',
        "--metrics", "x >= 0.90", "--design", "run the bench",
        "--scope", "src/**", "--lineage", "none",
        "--raw-samples", f"docs/experiments/{rid}/raw/samples.jsonl",
    ]


def _cli(args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*create-record\.py [^`\n]+?)`", text)]


def _gate_commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*run_experiment\.py [^`\n]+?)`", text)]


def _assert_rooted(command: str, root: pathlib.Path, *needles: str) -> None:
    assert command.startswith("python3 " + str(SCRIPT) + " "), command
    assert command.endswith(f"--project-root {shlex.quote(str(root))}"), command
    for needle in needles:
        assert needle in command, (needle, command)


def test_existing_record_refusal_runs_rooted_force_command_from_elsewhere(tmp_path):
    project = tmp_path / "project"
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    argv = _experiment_args(project)
    first = _cli(argv, cwd)
    assert first.returncode == 0, first.stderr
    record = project / "docs" / "experiments" / "E-901.md"
    before = record.read_text(encoding="utf-8")
    dup = _cli(argv, cwd)
    assert dup.returncode == 2 and "already exists" in dup.stderr
    assert record.read_text(encoding="utf-8") == before
    commands = _commands(dup.stderr)
    assert len(commands) == 1, dup.stderr
    command = commands[0]
    _assert_rooted(command, project.resolve(), "--id E-901", "--force")
    assert "use --force to overwrite" not in dup.stderr
    record.write_text("sentinel\n", encoding="utf-8")
    run = _run(command, cwd)
    assert run.returncode == 0, run.stderr
    assert "sentinel" not in record.read_text(encoding="utf-8")
    assert not list(cwd.iterdir())


def test_claimed_id_refusal_names_rooted_next_free_id_command(tmp_path):
    project = tmp_path / "project"
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    legacy = project / "docs" / "experiments" / "E-901-gate.md"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("legacy claim\n", encoding="utf-8")
    res = _cli(_experiment_args(project), cwd)
    assert res.returncode == 2 and "Duplicate record ID" in res.stderr
    assert legacy.read_text(encoding="utf-8") == "legacy claim\n"
    commands = _commands(res.stderr)
    assert len(commands) == 1, res.stderr
    command = commands[0]
    _assert_rooted(command, project.resolve(), "--id E-902")
    assert "--force" not in command
    assert "Pick a free id with --id" not in res.stderr
    run = _run(command, cwd)
    assert run.returncode == 0, run.stderr
    assert (project / "docs" / "experiments" / "E-902.md").is_file()
    assert legacy.read_text(encoding="utf-8") == "legacy claim\n"
    assert not list(cwd.iterdir())


def test_non_gate_kind_and_relative_root_preserve_argv(tmp_path):
    project = tmp_path / "my project"
    cwd = project / "elsewhere"
    cwd.mkdir(parents=True)
    ir_args = [
        "--project-root", "..", "--kind", "ir", "--id", "IR-001",
        "--title", "readiness", "--field", "Research inputs=E-901",
        "--field", "Success criteria=runnable remedy",
        "--field", "Decision=READY", "--field", "Next step=sprint planning",
    ]
    assert _cli(ir_args, cwd).returncode == 0
    dup = _cli(ir_args, cwd)
    assert dup.returncode == 2
    command = _commands(dup.stderr)[0]
    _assert_rooted(command, project.resolve(), "--kind ir", "--id IR-001",
                   "--field", "Decision=READY", "--force")
    assert " --project-root .." not in command
    assert not list(cwd.iterdir())


def test_benign_outputs_stay_quiet_and_gate_hints_stay_anchored(tmp_path):
    project = tmp_path / "project"
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    fresh = _cli(_experiment_args(project), cwd)
    assert fresh.returncode == 0
    hints = _gate_commands(fresh.stdout)
    assert len(hints) == 2
    assert all(h.startswith("python3 " + str(GATE) + " ") for h in hints)
    assert not _commands(fresh.stdout + fresh.stderr)

    ir = _cli([
        "--project-root", str(project), "--kind", "ir", "--id", "IR-010",
        "--title", "readiness", "--field", "Research inputs=E-901",
        "--field", "Success criteria=quiet",
        "--field", "Decision=READY", "--field", "Next step=planning",
    ], cwd)
    assert ir.returncode == 0 and "run_experiment" not in ir.stdout
    assert not _commands(ir.stdout + ir.stderr)

    missing = _cli(["--project-root", str(project), "--kind", "experiment",
                    "--id", "E-912", "--title", " "], cwd)
    assert missing.returncode == 2 and "--title is required" in missing.stderr
    assert not _commands(missing.stdout + missing.stderr)
    assert not list(cwd.iterdir())
