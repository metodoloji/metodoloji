"""E-441: gate and offer plugin-script remedies target the diagnosed project.

The bench `scripts/bench/bench_gate_offer_remedy_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import importlib.util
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

from modules import audit  # noqa: E402
from modules import guard  # noqa: E402
from modules import story_quality  # noqa: E402

STORY_DONE = """# Story: S-001 — demo

- **Status:** done
- **Rigor Tier:** 1

## Definition of Done

- [ ] DoD-001: check
"""

STORY_REVIEW = """# Story: S-002 — demo

- **Status:** review
- **Rigor Tier:** 2

## Acceptance Criteria
- [AC-001] Given a case When run Then it passes
"""

STORY_IN_PROGRESS = """# Story: S-001 — demo

- **Status:** in-progress
- **Rigor Tier:** 1
"""


def _mk(root: pathlib.Path, rel: str, text: str) -> pathlib.Path:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})


def test_guard_qr_remedy_is_anchored_rooted_and_names_absolute_story(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    story = _mk(root, "docs/development/stories/S-001.md", STORY_DONE)
    command = guard._qr_remedy(str(root), ["S-001"])
    assert command.startswith("python3 " + str(PLUGIN / "scripts/create-qr-record.py") + " ")
    assert str(story) in command
    assert f"--project-root {root}" in command
    proc = _run(command, cwd)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (root / "docs/quality/QR-001.md").is_file()
    assert not list(cwd.iterdir())


def test_story_quality_remedies_are_anchored_rooted_and_run_from_elsewhere(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    _mk(root, "docs/development/stories/S-001.md", STORY_DONE)
    (root / "docs/quality").mkdir(parents=True)
    ok, reason = story_quality._validate_methodology_chain(
        STORY_DONE, "docs/development/stories/S-001.md", str(root))
    assert ok is False
    command = reason.split("Run: ", 1)[1].strip()
    assert command.startswith("python3 " + str(PLUGIN / "scripts/create-qr-record.py") + " ")
    assert str(root / "docs/development/stories/S-001.md") in command
    assert f"--project-root {root}" in command
    proc = _run(command, cwd)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (root / "docs/quality/QR-001.md").is_file()
    assert not list(cwd.iterdir())

    root2 = tmp_path / "project2"
    root2.mkdir()
    cwd2 = tmp_path / "elsewhere2"
    cwd2.mkdir()
    _mk(root2, "docs/development/stories/S-002.md", STORY_REVIEW)
    ok2, reason2 = story_quality._validate_methodology_chain(
        STORY_REVIEW, "docs/development/stories/S-002.md", str(root2))
    assert ok2 is False
    command2 = reason2.split("Run: ", 1)[1].strip()
    assert command2.startswith(
        "python3 " + str(PLUGIN / "scripts/create-methodology-record.py") + " ")
    assert str(root2 / "docs/development/stories/S-002.md") in command2
    assert f"--project-root {root2}" in command2
    proc2 = _run(command2, cwd2)
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr
    created = [p.name for p in (root2 / "docs/development/stories").glob("S-*.md")
               if p.name != "S-002.md"]
    assert created
    assert not list(cwd2.iterdir())


def test_workflow_offer_is_anchored_rooted_and_adopts_the_diagnosed_project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    _mk(root, "docs/development/stories/S-001.md", STORY_IN_PROGRESS)
    offer = audit._workflow_offer(str(root))
    commands = re.findall(r"`([^`]+)`", offer)
    assert len(commands) == 1, offer
    command = commands[0]
    assert command.startswith("python3 " + str(PLUGIN / "hooks/scripts/workflow.py") + " ")
    assert "adopt --story S-1" in command
    assert f"--project-root {root}" in command
    proc = _run(command, cwd)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert list((root / ".metodoloji/workflow").glob("*.state.json"))
    assert not (cwd / ".metodoloji").exists()
    assert audit._workflow_offer(str(root)) == ""


def test_chain_gate_sync_remedy_is_anchored_and_rooted(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "test_e441_chain_gate", PLUGIN / "hooks/scripts/chain-gate.py")
    cg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cg)
    root = tmp_path / "project"
    root.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    story = _mk(root, "docs/development/stories/S-900.md",
                "# Methodology Record: S-900\n\n| Field | Value |\n|------|-------|\n"
                "| Status | done |\n| Experiment Refs | E-900 (APPROVED) |\n\n"
                "## Quality Record (QR)\n\n| DoD Item | Status | Evidence | Date |\n"
                "|----------|--------|----------|------|\n"
                "| DoD-001 | ⏳ pending | — | — |\n### QR Summary\n"
                "- **Total DoD Items**: 1\n- **Passed**: 0\n- **Failed**: 0\n"
                "- **Pending**: 1\n- **QR Record Path**: docs/quality/QR-900.md\n")
    _mk(root, "docs/quality/QR-900.md",
        "# Quality Record: QR-900\n\n- **Status:** APPROVED\n\n| Story | S-900 |\n\n"
        "| DoD Item | Status | Evidence | Date |\n|----------|-------|-------|-------|\n"
        "| DoD-001 | ✅ passed | fixture | 2026-09-19 |\n")
    cg._SLUG = "S-900"
    # The stage emits its remedy on stdout; capture it via a subprocess-free run.
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cg._gate_qr(root)
    assert rc == 1
    commands = re.findall(r"`([^`]+)`", buf.getvalue())
    assert len(commands) == 1, buf.getvalue()
    command = commands[0]
    assert command.startswith("python3 " + str(PLUGIN / "scripts/sync-story-qr.py") + " ")
    assert f"--project-root {root}" in command
    proc = _run(command, cwd)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "| DoD-001 | ✅ passed" in story.read_text(encoding="utf-8")
    assert not list(cwd.iterdir())
