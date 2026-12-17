"""E-319: prepass reads the shipped overview, activation and trigger shapes."""

from __future__ import annotations

import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
PREPASS = ROOT / "skills" / "workflow-builder" / "scripts" / "prepass-workflow-integrity.py"
PRINCIPLES = ROOT / "skills" / "workflow-builder" / "references" / "skill-quality-principles.md"
STANDARD = ROOT / "skills" / "workflow-builder" / "references" / "standard-fields.md"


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


def _sections(issues):
    return [i for i in issues if i["category"] == "sections"]


def test_overview_accepts_goal_or_opening_paragraph_and_flags_missing(tmp_path):
    module = _load_prepass()
    fm = "---\nname: fixture\ndescription: 'Fixture. Use when testing.'\n---\n"
    goal = _make_skill(tmp_path, "goal", fm,
                       "**Goal:** Do the thing.\n\n## On Activation\n\n1. Run.\n")
    opening = _make_skill(tmp_path, "opening", fm,
                          "Does the thing for the caller.\n\n## On Activation\n\n1. Run.\n")
    missing = _make_skill(tmp_path, "missing", fm, "## On Activation\n\n1. Run.\n")
    assert not _sections(module.scan_workflow_integrity(goal)["issues"])
    assert not _sections(module.scan_workflow_integrity(opening)["issues"])
    assert any("overview" in i["issue"].lower()
               for i in _sections(module.scan_workflow_integrity(missing)["issues"]))


def test_activation_accepts_shipped_entry_sections_and_flags_missing_workflow(tmp_path):
    module = _load_prepass()
    fm = "---\nname: fixture\ndescription: 'Fixture. Use when testing.'\n---\n"
    flow = _make_skill(tmp_path, "flow", fm,
                       "**Goal:** Do the thing.\n\n## FLOW\n\n### Step 0: Activation\n\n"
                       "1. Run.\n")
    steps = _make_skill(tmp_path, "steps", fm,
                        "**Goal:** Do the thing.\n\n## Steps\n\n1. Run.\n")
    util = _make_skill(tmp_path, "util", fm,
                       "**Goal:** Report the verdict.\n\n## Verdicts\n\n| V | M |\n")
    workflow = _make_skill(tmp_path, "workflow", fm,
                           "**Goal:** Do the thing.\n\n1. Read `steps/step-01-plan.md`.\n")
    for skill in (flow, steps, util):
        assert not _sections(module.scan_workflow_integrity(skill)["issues"])
    assert any("activation" in i["issue"].lower()
               for i in _sections(module.scan_workflow_integrity(workflow)["issues"]))


def test_description_accepts_trigger_clause_variants_and_flags_missing():
    module = _load_prepass()
    for desc in ("Runs it. Use when testing.",
                 "Runs it. Use before a release.",
                 "Runs it. Use if the user asks.",
                 "Runs it. Use on first contact."):
        _fm, findings = module.parse_frontmatter(
            f"---\nname: fixture\ndescription: '{desc}'\n---\n")
        assert not [f for f in findings if "trigger phrase" in f["issue"].lower()], desc
    _fm, findings = module.parse_frontmatter(
        "---\nname: fixture\ndescription: 'Runs it.'\n---\n")
    assert any("trigger phrase" in f["issue"].lower() for f in findings)


def test_builder_docs_state_overview_and_trigger_variants():
    principles = PRINCIPLES.read_text(encoding="utf-8")
    standard = STANDARD.read_text(encoding="utf-8")
    assert "Use before" in principles and "Use if" in principles and "Use on" in principles
    assert "heading is optional" in standard and "**Goal:**" in standard


def test_shipped_skills_produce_no_prepass_findings():
    module = _load_prepass()
    skills = sorted((ROOT / "skills").glob("*/SKILL.md"))
    assert len(skills) == 48
    for path in skills:
        result = module.scan_workflow_integrity(path.parent)
        assert result["issues"] == [], f"{path.parent.name}: {result['issues']}"
