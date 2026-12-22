"""E-455: migrate-contract-records' report remedy names a runnable rooted command.

The bench `scripts/bench/bench_migrate_contract_reports_root_anchoring.py` is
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
SCRIPT = PLUGIN / "scripts" / "migrate-contract-records.py"
CENSUS = ("the twelve enumerated cases in the shipped regression suite are "
          "the complete closed population")


def _record(hypothesis: str, *, census: str = "", kind: str = "") -> str:
    lines = ["## Experiment: E-900 — fixture", "- **Status:** completed"]
    if kind:
        lines.append(f"- **Record Kind:** {kind}")
    lines += ["- **Theory:** t", f"- **Hypothesis:** {hypothesis}"]
    if census:
        lines.append(f"- **Census:** {census}")
    return "\n".join(lines) + "\n"


def _records(root: pathlib.Path) -> pathlib.Path:
    base = root / "records"
    base.mkdir(parents=True, exist_ok=True)
    (base / "E-001.md").write_text(
        _record('H-1: "x == 1.0"', census=CENSUS), encoding="utf-8")
    (base / "E-002.md").write_text(
        _record('H-2: "accuracy >= 0.9"'), encoding="utf-8")
    return base


def _cli(args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=env)


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=env)


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*migrate-contract-records\.py [^`\n]+?)`", text)]


def test_report_footer_names_rooted_apply_and_it_runs_from_elsewhere(tmp_path):
    project = tmp_path / "my project"
    base = _records(project)
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    before = (base / "E-001.md").read_text(encoding="utf-8")
    report = _cli(["--records-dir", str(base)], cwd)
    assert report.returncode == 0 and "report-only" in report.stdout
    assert (base / "E-001.md").read_text(encoding="utf-8") == before
    commands = _commands(report.stdout)
    assert len(commands) == 1, report.stdout
    command = commands[0]
    assert command.startswith("python3 " + str(SCRIPT) + " --apply ")
    assert command.endswith("--records-dir " + shlex.quote(str(base.resolve())))
    assert "re-run with --apply" not in report.stdout

    run = _run(command, cwd)
    assert run.returncode == 0, run.stderr
    assert "- **Record Kind:** contract" in (base / "E-001.md").read_text(encoding="utf-8")
    assert "Record Kind" not in (base / "E-002.md").read_text(encoding="utf-8")
    after = _cli(["--records-dir", str(base)], cwd)
    assert after.returncode == 0 and "no legacy contract record" in after.stdout
    assert not _commands(after.stdout + after.stderr)
    assert not list(cwd.iterdir())


def test_relative_records_dir_json_and_no_writable_stay_clean(tmp_path):
    project = tmp_path / "my project"
    base = _records(project)
    cwd = project / "elsewhere"
    cwd.mkdir()
    rel = _cli(["--records-dir", "../records"], cwd)
    command = _commands(rel.stdout)[0]
    assert command.endswith("--records-dir " + shlex.quote(str(base.resolve())))
    assert _run(command, cwd).returncode == 0
    assert not list(cwd.iterdir())

    machine = _cli(["--records-dir", str(base), "--json"], cwd)
    rows = json.loads(machine.stdout)
    assert len(rows) == 2 and "`" not in machine.stdout

    quiet = tmp_path / "quiet"
    quiet.mkdir()
    (quiet / "E-003.md").write_text(
        _record('H-3: "accuracy >= 0.9"'), encoding="utf-8")
    res = _cli(["--records-dir", str(quiet)], cwd)
    assert res.returncode == 0 and not _commands(res.stdout)

    missing = _cli(["--records-dir", str(tmp_path / "nope")], cwd)
    assert missing.returncode == 2 and "ERROR: not a directory" in missing.stderr
    assert not _commands(missing.stdout + missing.stderr)
