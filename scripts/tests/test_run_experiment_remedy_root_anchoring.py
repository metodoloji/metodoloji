"""E-442: remaining run_experiment remedies target the diagnosed project.

The bench `scripts/bench/bench_run_experiment_remedy_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live surfaces.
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
ENGINE = PLUGIN / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard  # noqa: E402
from modules import config  # noqa: E402
from modules import guard  # noqa: E402
from modules import stop  # noqa: E402

RUN_EXP = str(PLUGIN / "skills" / "research-experiment" / "scripts" / "run_experiment.py")

PLAN_RECORD = """## Experiment: E-066 — plan
- **Status:** planned
- **Theory:** t
- **Hypothesis:** H-066: "rate == 1.0"
- **Measurement Metrics:** rate == 1.0
- **Experiment Design:** d
- **Code Scope:** none

## Implementation Plan (GRP)

- **Planned Files:** src/a.py, src/b.py
- **Amendments:** none
"""

STAGED_RECORD = """## Experiment: E-002 — staged fixture
- **Status:** planned
- **Theory:** fixture theory
- **Hypothesis:** H-002: "fixture_rate >= 0.90"
- **Measurement Metrics:** fixture_rate >= 0.90
- **Experiment Design:** fixture design
- **Code Scope:** scripts/bench/bench_e002_fixture.py
- **Raw Results:** <gate writes>
- **Decision:** <gate writes>
"""


def _mk(root: pathlib.Path, rel: str, text: str) -> pathlib.Path:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _run(command: str, cwd: pathlib.Path,
         extra_env: dict | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           **(extra_env or {})}
    return subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=env)


def _guard_deny(root: pathlib.Path, monkeypatch) -> dict:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    monkeypatch.setattr(config, "_hook_gate_value", lambda key: "hard")
    return guard.guard({"tool_name": "file_editor",
                        "tool_input": {"path": "src/app.py", "content": "x = 1"}})


def test_guard_run_and_amend_remedies_are_anchored_rooted_and_amend_from_elsewhere(
        tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    res = _guard_deny(root, monkeypatch)
    reason = res["reason"]
    assert res["decision"] == "deny"
    expected = str(root / "docs/experiments/E-XXX.md")
    run_cmd = re.search(
        r"get approval with (python3 .+? --project-root \S+)", reason).group(1)
    amend_cmd = re.search(
        r"without re-measuring: (python3 .+? --project-root \S+)\.", reason).group(1)
    for command in (run_cmd, amend_cmd):
        assert command.startswith("python3 " + RUN_EXP + " ")
        assert f"--project-root {root}" in command
        assert expected in command
    assert "--run <cmd>" in run_cmd
    assert "--files src/app.py" in amend_cmd

    rec = _mk(root, "docs/experiments/E-010.md", PLAN_RECORD.replace("E-066", "E-010"))
    actual = amend_cmd.replace(expected, str(rec)).replace('"<why>"', '"needed"')
    proc = _run(actual, cwd)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "src/app.py" in rec.read_text(encoding="utf-8")
    assert not list(cwd.iterdir())


def test_guard_verify_and_staged_commands_name_absolute_diagnosed_records(
        tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    rec = _mk(root, "docs/experiments/E-001.md",
              "## Experiment: E-001 — x\n- **Status:** planned\n")
    ok, reason, _ = guard._validate_story_experiment_refs(
        "---\nexperiment_refs:\n  - id: E-001\n    status: planned\n---\n# Story\n",
        str(root))
    assert ok is False
    verify = reason.split("Run: ", 1)[1].strip()
    assert verify.startswith("python3 " + RUN_EXP + " ")
    assert "--verify --record " + str(rec) in verify
    assert f"--project-root {root}" in verify
    proc = _run(verify, cwd)
    assert proc.returncode == 1
    assert "cannot read record" not in proc.stderr
    assert not list(cwd.iterdir())

    root2 = tmp_path / "project2"
    root2.mkdir()
    staged_rec = _mk(root2, "docs/experiments/E-002.md", STAGED_RECORD)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root2))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard.guard({"tool_name": "file_editor",
                       "tool_input": {"path": "scripts/bench/bench_e002_fixture.py",
                                      "content": "print(1)"}})
    warnings = " ".join(res.get("methodology_warnings", []))
    command = warnings.split("gate measurement run: ", 1)[1].split(",", 1)[0].strip()
    assert command.startswith("python3 " + RUN_EXP + " ")
    assert "--record " + str(staged_rec) in command
    assert f"--project-root {root2}" in command
    assert "E-XXX.md" not in command


def test_stop_and_session_plan_amend_commands_target_the_diagnosed_record(
        tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    rec = _mk(root, "docs/experiments/E-066.md", PLAN_RECORD)
    _mk(root, "src/a.py", "x = 1\n")
    note = stop._plan_progress_note(str(root), ["src/a.py"])
    command = note.split("plan with ", 1)[1].rstrip(".")
    assert command.startswith("python3 " + RUN_EXP + " ")
    assert "--amend-plan " + str(rec) in command
    assert f"--project-root {root}" in command
    assert "--files <file>" in command
    actual = command.replace("<file>", "src/c.py").replace('"<why>"', '"needed"')
    proc = _run(actual, cwd)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "src/c.py" in rec.read_text(encoding="utf-8")
    assert not list(cwd.iterdir())

    root2 = tmp_path / "project2"
    root2.mkdir()
    rec2 = _mk(root2, "docs/experiments/E-067.md", PLAN_RECORD.replace("E-066", "E-067"))
    _mk(root2, "src/a.py", "x = 1\n")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root2))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    monkeypatch.setattr(blackboard, "pending_handoff_channels", lambda _root: {})
    from modules import audit
    ctx = audit.session_start({"cwd": str(root2)})["additionalContext"]
    assert "--amend-plan " + str(rec2) in ctx
    assert f"--project-root {root2}" in ctx
    assert "--files <file>" in ctx
