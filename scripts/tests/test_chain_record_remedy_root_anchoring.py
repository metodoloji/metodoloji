"""E-463: missing IR/SP/PR chain remedies name runnable rooted draft commands.

The bench `scripts/bench/bench_chain_record_remedy_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live gate surfaces.
"""

from __future__ import annotations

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

from modules import guard  # noqa: E402
from modules import story_quality  # noqa: E402

SCRIPT = PLUGIN / "scripts" / "create-record.py"
LEGACY = (
    "Run check-implementation-readiness",
    "Run sprint-planning",
    "Create PR record before deploying",
    "Create IR record before sprint planning",
    "Create IR record first",
    "Stories cannot be planned without IR",
)
STORY = (
    "# Story: {key} — demo\n\n"
    "- **Status:** done\n"
    "- **Rigor Tier:** 3\n"
    "{extra}"
)


def _write(path: pathlib.Path, text: str) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return re.findall(r"`(python3 [^`\n]*create-record\.py [^`\n]*)`", text or "")


def _anchored(command: str, root: pathlib.Path, kind: str) -> bool:
    return (command.startswith("python3 " + shlex.quote(str(SCRIPT)) + " ")
            and f"--kind {kind} " in command
            and command.endswith(
                "--project-root " + shlex.quote(str(root.resolve()))))


def _project(base: pathlib.Path, *, story="S-001", sprint="",
             qr=False, ir=False) -> pathlib.Path:
    extra = f"- **Sprint:** {sprint}\n" if sprint else ""
    _write(base / "docs" / "development" / "stories" / f"{story}.md",
           STORY.format(key=story, extra=extra))
    if qr:
        _write(base / "docs" / "quality" / "QR-001.md",
               f"# Quality Record: QR-001\n\n- **Status:** APPROVED\n\n"
               f"| Story | {story} |\n")
    if ir:
        _write(base / "docs" / "development" / "IR-001.md",
               "# Implementation Readiness: IR-001 — fixture\n\n"
               "- **Status:** READY\n")
    return base


def test_gate_ir_sp_pr_remedies_are_rooted_and_run_from_elsewhere(tmp_path):
    root = tmp_path / "project"
    _project(root, sprint="SP-002", qr=True, ir=True)
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    # Missing SP on commit: the command names the cited SP id.
    commit = guard._check_gate_records(str(root), "git commit blocked")
    assert commit["decision"] == "deny"
    assert "Sprint Planning" in commit["reason"]
    assert not any(phrase in commit["reason"] for phrase in LEGACY)
    sp_commands = _commands(commit["reason"])
    assert len(sp_commands) == 1, commit["reason"]
    assert _anchored(sp_commands[0], root, "sp")
    assert "--id SP-002" in sp_commands[0]
    assert "Stories=S-001" in sp_commands[0]
    assert _run(sp_commands[0], cwd).returncode == 0
    sp = root / "docs" / "development" / "SP-002.md"
    assert sp.is_file() and "S-001" in sp.read_text(encoding="utf-8")
    assert guard._check_gate_records(str(root), "git commit blocked")["decision"] == "allow"

    # Missing PR on deploy: execute its anchored draft command.
    deploy = guard._check_gate_records(str(root), "Deploy blocked",
                                       include_pr=True)
    assert deploy["decision"] == "deny"
    assert "Production Readiness" in deploy["reason"]
    assert not any(phrase in deploy["reason"] for phrase in LEGACY)
    pr_commands = _commands(deploy["reason"])
    assert len(pr_commands) == 1, deploy["reason"]
    assert _anchored(pr_commands[0], root, "pr")
    assert "Stories=S-001" in pr_commands[0]
    assert _run(pr_commands[0], cwd).returncode == 0
    assert (root / "docs" / "development" / "PR-001.md").is_file()
    assert guard._check_gate_records(str(root), "Deploy blocked",
                                     include_pr=True)["decision"] == "allow"
    assert not list(cwd.iterdir())


def test_gate_missing_ir_remedy_runs_with_relative_spaced_root(tmp_path):
    base = tmp_path / "my workspace"
    root = base / "project"
    _project(root, qr=True)
    cwd = tmp_path / "other place"
    cwd.mkdir()
    rel_root = os.path.relpath(root, os.getcwd())
    res = guard._check_gate_records(rel_root, "git commit blocked")
    assert res["decision"] == "deny"
    assert "Implementation Readiness" in res["reason"]
    assert not any(phrase in res["reason"] for phrase in LEGACY)
    commands = _commands(res["reason"])
    assert len(commands) == 1, res["reason"]
    assert _anchored(commands[0], root, "ir")
    assert f"--project-root {rel_root}" not in commands[0]
    assert _run(commands[0], cwd).returncode == 0
    ir = root / "docs" / "development" / "IR-001.md"
    assert ir.is_file()
    assert "# Implementation Readiness: IR-001" in ir.read_text(encoding="utf-8")
    assert guard._check_gate_records(str(root), "git commit blocked")["decision"] == "allow"
    assert not list(cwd.iterdir())


def test_story_quality_sp_and_ir_issues_carry_runnable_drafts(tmp_path):
    root = tmp_path / "project"
    _project(root, sprint="SP-003")
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    story_rel = "docs/development/stories/S-001.md"
    content = (root / story_rel).read_text(encoding="utf-8")
    ok, reason = story_quality._validate_methodology_chain(
        content, story_rel, str(root))
    assert ok is False
    assert "no SP record found for S-001" in reason
    assert not any(phrase in reason for phrase in LEGACY)
    sp_cmd = next(c for c in _commands(reason) if "--kind sp" in c)
    assert _anchored(sp_cmd, root, "sp") and "--id SP-003" in sp_cmd
    assert _run(sp_cmd, cwd).returncode == 0
    assert (root / "docs" / "development" / "SP-003.md").is_file()

    # SP citing a missing IR id gets an anchored draft with that exact id.
    root2 = tmp_path / "project2"
    _project(root2, story="S-002", sprint="SP-004")
    _write(root2 / "docs" / "development" / "SP-004.md",
           "# Sprint: SP-004 — fixture\n\n- **Status:** planned\n"
           "- **Readiness input:** IR-007\n- **Sprint goal:** x\n"
           "- **Stories:** S-002\n")
    rel2 = "docs/development/stories/S-002.md"
    content2 = (root2 / rel2).read_text(encoding="utf-8")
    ok2, reason2 = story_quality._validate_methodology_chain(
        content2, rel2, str(root2))
    assert ok2 is False and "IR record not found" in reason2
    assert not any(phrase in reason2 for phrase in LEGACY)
    ir_cmd = next(c for c in _commands(reason2) if "--kind ir" in c)
    assert _anchored(ir_cmd, root2, "ir") and "--id IR-007" in ir_cmd
    assert _run(ir_cmd, cwd).returncode == 0
    assert (root2 / "docs" / "development" / "IR-007.md").is_file()

    # SP without an IR reference gets a next-free IR draft plus the SP step.
    root3 = tmp_path / "project3"
    _project(root3, story="S-003", sprint="SP-005")
    _write(root3 / "docs" / "development" / "SP-005.md",
           "# Sprint: SP-005 — fixture\n\n- **Status:** planned\n"
           "- **Sprint goal:** x\n- **Stories:** S-003\n")
    rel3 = "docs/development/stories/S-003.md"
    content3 = (root3 / rel3).read_text(encoding="utf-8")
    ok3, reason3 = story_quality._validate_methodology_chain(
        content3, rel3, str(root3))
    assert ok3 is False
    assert "does not reference any Implementation Readiness" in reason3
    assert "then add its IR id to SP SP-005" in reason3
    assert not any(phrase in reason3 for phrase in LEGACY)
    free_cmd = next(c for c in _commands(reason3) if "--kind ir" in c)
    assert _anchored(free_cmd, root3, "ir") and "--id " not in free_cmd
    assert _run(free_cmd, cwd).returncode == 0
    assert list((root3 / "docs" / "development").glob("IR-*.md"))
    assert not list(cwd.iterdir())
