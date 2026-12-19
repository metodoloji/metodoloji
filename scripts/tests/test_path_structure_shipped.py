"""E-324: shipped skills keep prompt files in steps/ or references/, not the root."""

from __future__ import annotations

import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
PATH_STANDARDS = ROOT / "skills" / "workflow-builder" / "scripts" / "scan-path-standards.py"


def _load():
    spec = importlib.util.spec_from_file_location("scan_path_standards", PATH_STANDARDS)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_shipped_skills_have_no_root_prompt_file():
    module = _load()
    shipped = sorted((ROOT / "skills").glob("*/SKILL.md"))
    assert len(shipped) == 49
    for path in shipped:
        findings = module.scan_skill(path.parent, skip_fenced=True)["findings"]
        bad = [f for f in findings if f["category"] == "structure"]
        assert not bad, f"{path.parent.name}: {bad[:3]}"


def test_moved_prompt_files_live_in_steps_or_references():
    moved = [
        "checkpoint-preview/steps/step-01-orientation.md",
        "checkpoint-preview/references/generate-trail.md",
        "create-story/references/discover-inputs.md",
        "dev-auto/steps/step-03-implement.md",
        "dev-auto/references/compile-epic-context.md",
        "quick-dev/steps/step-oneshot.md",
        "quick-dev/references/sync-sprint-status.md",
        "research-experiment/references/experiment-log.md",
        "workflow/references/running.md",
    ]
    for rel in moved:
        assert (ROOT / "skills" / rel).is_file(), rel


def test_root_prompt_file_is_still_flagged(tmp_path):
    module = _load()
    skill = tmp_path / "root"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: root\ndescription: 'Root. Use when testing.'\n---\n",
        encoding="utf-8")
    (skill / "extra-prompt.md").write_text("Extra.\n", encoding="utf-8")
    categories = {f["category"] for f in module.scan_skill(skill)["findings"]}
    assert "structure" in categories
