"""E-318: prepass reads the shipped skill shape for stage references and triggers."""

from __future__ import annotations

import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
PREPASS = ROOT / "skills" / "workflow-builder" / "scripts" / "prepass-workflow-integrity.py"


def _load_prepass():
    spec = importlib.util.spec_from_file_location("prepass_workflow_integrity", PREPASS)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _make_skill(tmp_path, name: str, frontmatter: str, body: str) -> pathlib.Path:
    skill = tmp_path / name
    skill.mkdir()
    (skill / "SKILL.md").write_text(frontmatter + "\n# {name}\n\n" + body,
                                    encoding="utf-8")
    return skill


def test_triggers_is_an_allowed_frontmatter_field():
    module = _load_prepass()
    fm, findings = module.parse_frontmatter(
        "---\nname: fixture\ndescription: 'Fixture. Use when testing.'\n"
        "triggers: [\"fixture\", \"/fixture\"]\n---\n")
    assert fm is not None and "triggers" in fm
    assert not any(f["category"] == "frontmatter"
                   and "Extra frontmatter" in f["issue"] for f in findings)


def test_steps_dir_stage_references_resolve(tmp_path):
    skill = _make_skill(
        tmp_path, "steps-fixture",
        "---\nname: steps-fixture\ndescription: 'Fixture. Use when testing.'\n---\n",
        "## Overview\n\nBody.\n\n## On Activation\n\n"
        "1. Read `./steps/step-01-discover.md`.\n")
    (skill / "steps").mkdir()
    (skill / "steps" / "step-01-discover.md").write_text(
        "Next: `steps/step-02-plan.md`.\n", encoding="utf-8")
    (skill / "steps" / "step-02-plan.md").write_text("Done.\n", encoding="utf-8")
    result = _load_prepass().scan_workflow_integrity(skill)
    assert not [i for i in result["issues"]
                if i["category"] in ("missing-stage", "naming")]


def test_missing_stage_is_still_flagged(tmp_path):
    skill = _make_skill(
        tmp_path, "missing-fixture",
        "---\nname: missing-fixture\ndescription: 'Fixture. Use when testing.'\n---\n",
        "## Overview\n\nBody.\n\n## On Activation\n\n"
        "1. Read `steps/step-01-missing.md`.\n")
    result = _load_prepass().scan_workflow_integrity(skill)
    missing = [i for i in result["issues"] if i["category"] == "missing-stage"]
    assert missing and missing[0]["severity"] == "critical"


def test_unknown_frontmatter_field_is_still_flagged(tmp_path):
    skill = _make_skill(
        tmp_path, "unknown-fixture",
        "---\nname: unknown-fixture\ndescription: 'Fixture. Use when testing.'\n"
        "unknown_field: value\n---\n",
        "## Overview\n\nBody.\n\n## On Activation\n\n1. Run.\n")
    result = _load_prepass().scan_workflow_integrity(skill)
    assert any(i["category"] == "frontmatter"
               and "Extra frontmatter fields: unknown_field" in i["issue"]
               for i in result["issues"])


def test_shipped_skills_have_no_stage_or_extra_field_findings():
    module = _load_prepass()
    skills = sorted((ROOT / "skills").glob("*/SKILL.md"))
    assert len(skills) == 49
    for path in skills:
        result = module.scan_workflow_integrity(path.parent)
        bad = [i for i in result["issues"]
               if i["category"] in ("missing-stage", "naming")
               or (i["category"] == "frontmatter"
                   and "Extra frontmatter fields" in i["issue"])]
        assert not bad, f"{path.parent.name}: {bad}"
