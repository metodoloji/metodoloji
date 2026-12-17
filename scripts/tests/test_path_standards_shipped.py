"""E-321: path standards reads shipped home paths and shipped skills use bare paths."""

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


def _skill(tmp_path, name: str, body: str) -> pathlib.Path:
    skill = tmp_path / name
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: fixture\ndescription: 'Fixture. Use when testing.'\n---\n\n"
        "# Fixture\n\n" + body, encoding="utf-8")
    return skill


def test_documented_home_paths_pass_and_other_home_paths_are_flagged(tmp_path):
    module = _load()
    good = _skill(tmp_path, "good",
                  "Paths: `~/.metodoloji/gate-key`, `~/.claude/plugins/cache/x`, "
                  "`~/.openhands/plugins/installed/x`, `~/evals/out`.\n")
    bad = _skill(tmp_path, "bad", "Path: `~/secret/file`.\n")
    good_findings = module.scan_skill(good)["findings"]
    bad_findings = module.scan_skill(bad)["findings"]
    assert not [f for f in good_findings if f["category"] == "absolute-path"]
    assert [f for f in bad_findings if f["category"] == "absolute-path"]


def test_shipped_skills_have_no_absolute_relative_or_cross_dir_findings():
    module = _load()
    shipped = sorted((ROOT / "skills").glob("*/SKILL.md"))
    assert len(shipped) == 48
    for path in shipped:
        findings = module.scan_skill(path.parent, skip_fenced=True)["findings"]
        bad = [f for f in findings
               if f["category"] in ("absolute-path", "relative-prefix",
                                    "cross-dir-dot-slash")]
        assert not bad, f"{path.parent.name}: {bad[:3]}"


def test_parent_and_cross_dir_violations_are_still_flagged(tmp_path):
    module = _load()
    skill = _skill(tmp_path, "bad", "Read `./references/guide.md` and "
                  "`../templates/guide.md`.\n")
    categories = {f["category"] for f in module.scan_skill(skill)["findings"]}
    assert "cross-dir-dot-slash" in categories
    assert "relative-prefix" in categories


def test_root_prompt_and_unknown_frontmatter_are_still_flagged(tmp_path):
    module = _load()
    skill = _skill(tmp_path, "root", "Body.\n")
    (skill / "extra-prompt.md").write_text("Extra.\n", encoding="utf-8")
    category = {f["category"] for f in module.scan_skill(skill)["findings"]}
    assert "structure" in category

    unknown = tmp_path / "unknown"
    unknown.mkdir()
    (unknown / "SKILL.md").write_text(
        "---\nname: unknown\ndescription: 'Unknown. Use when testing.'\n"
        "unknown_field: value\n---\n", encoding="utf-8")
    findings = module.scan_skill(unknown)["findings"]
    assert any(f["category"] == "frontmatter" for f in findings)
