"""E-312: chain-gate's story stage reads its chain in one freshness batch."""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "hooks" / "scripts" / "chain-gate.py"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("chain_gate_story_batch", SCRIPT)
chain_gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chain_gate)

from hooks.engine.modules import freshness  # noqa: E402
from hooks.engine.modules import story_quality  # noqa: E402

STORY = """# Story: S-900 — fixture

- **Status:** review
- **Rigor Tier:** 3
- **Sprint:** SP-900

## Acceptance Criteria

- [AC-001] **Given** a shell **When** it builds **Then** it exits 0
  - Experiment: STRUCT-001
  - Type: agent-verifiable
  - Measured: true
  - Verify: build
"""


@pytest.fixture
def project(tmp_path):
    dev = tmp_path / "docs" / "development"
    (dev / "stories").mkdir(parents=True)
    (dev / "structural").mkdir(parents=True)
    (tmp_path / "docs" / "experiments").mkdir(parents=True)
    (dev / "stories" / "S-900.md").write_text(STORY, encoding="utf-8")
    (dev / "stories" / "S-901.md").write_text(
        "# Methodology Record: S-901\n\n| Native Story | S-900 |\n",
        encoding="utf-8")
    (dev / "structural" / "STRUCT-001.md").write_text(
        "# Structural Scope: STRUCT-001\n\n"
        "- **Status:** declared\n"
        "- **Justification:** Scaffold only: nothing measurable here.\n"
        "- **Scope:** src/**\n",
        encoding="utf-8")
    (dev / "SP-900.md").write_text(
        "# Sprint Plan: SP-900\n\n- **Readiness input:** IR-900\n\nS-900\n",
        encoding="utf-8")
    (dev / "IR-900.md").write_text(
        "# Implementation Readiness: IR-900\n\n- **Research inputs:** E-900\n",
        encoding="utf-8")
    (tmp_path / "docs" / "experiments" / "E-900.md").write_text(
        "## Experiment: E-900 — fixture\n\n- **Status:** completed\n"
        "- **Decision:** APPROVED — fixture\n",
        encoding="utf-8")
    freshness.reset_cache()
    chain_gate._SLUG = "S-900"
    return tmp_path


def test_story_gate_runs_validation_and_qr_approval_in_one_batch(
        project, monkeypatch, capsys):
    seen = []
    original_validate = story_quality._validate_methodology_chain
    original_approval = story_quality._check_qr_approval

    def validate(*args, **kwargs):
        seen.append(("validate", freshness.record_walk_cache() is not None))
        return original_validate(*args, **kwargs)

    def approval(*args, **kwargs):
        seen.append(("approval", freshness.record_walk_cache() is not None))
        return original_approval(*args, **kwargs)

    monkeypatch.setattr(story_quality, "_validate_methodology_chain", validate)
    monkeypatch.setattr(story_quality, "_check_qr_approval", approval)
    assert chain_gate._gate_story(project) == 0
    assert seen == [("validate", True), ("approval", True)]
    assert freshness.record_walk_cache() is None
    assert "metadata and chain hold" in capsys.readouterr().out


def test_the_gate_reads_duplicate_sp_and_ir_records_once(
        project, monkeypatch, capsys):
    stats = {}
    original_stat = pathlib.Path.stat

    def stat(path, *args, **kwargs):
        name = str(path)
        if name.endswith(("SP-900.md", "IR-900.md")):
            stats[name] = stats.get(name, 0) + 1
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "stat", stat)
    assert chain_gate._gate_story(project) == 0
    assert stats[str(project / "docs" / "development" / "SP-900.md")] == 1
    assert stats[str(project / "docs" / "development" / "IR-900.md")] == 1
    capsys.readouterr()


def test_a_new_gate_call_sees_an_edited_sp_record(project, capsys):
    assert chain_gate._gate_story(project) == 0
    sp = project / "docs" / "development" / "SP-900.md"
    sp.write_text("# Sprint Plan: SP-900\n\nNo readiness input here.\n",
                  encoding="utf-8")
    freshness.reset_cache()
    assert chain_gate._gate_story(project) == 1
    out = capsys.readouterr().out
    assert "does not reference any Implementation Readiness" in out
