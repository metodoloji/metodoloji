"""E-320: workflow-builder lint gate accepts the shipped triggers field."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
QUICK_VALIDATE = ROOT / "skills" / "workflow-builder" / "scripts" / "quick_validate.py"
PATH_STANDARDS = ROOT / "skills" / "workflow-builder" / "scripts" / "scan-path-standards.py"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_quick_validate_default_allows_triggers_and_flags_extra_field(tmp_path):
    module = _load("quick_validate", QUICK_VALIDATE)
    assert module.DEFAULT_ALLOWED_KEYS == ["name", "description", "triggers"]
    good = tmp_path / "good"
    good.mkdir()
    (good / "SKILL.md").write_text(
        "---\nname: good\ndescription: 'Good skill. Use when testing.'\n"
        "triggers: [\"good\", \"/good\"]\n---\n", encoding="utf-8")
    errors = module.validate((good / "SKILL.md").read_text(encoding="utf-8"),
                             module.DEFAULT_ALLOWED_KEYS, 64, 1024)
    assert errors == []
    bad = "---\nname: good\ndescription: 'Good skill. Use when testing.'\n" \
          "unknown_field: value\n---\n"
    errors = module.validate(bad, module.DEFAULT_ALLOWED_KEYS, 64, 1024)
    assert any("unknown_field" in e["message"] for e in errors)


def test_scan_path_standards_frontmatter_accepts_triggers_and_flags_extra(tmp_path):
    module = _load("scan_path_standards", PATH_STANDARDS)
    assert "triggers" in module.VALID_FRONTMATTER_KEYS
    good = tmp_path / "SKILL.md"
    good.write_text(
        "---\nname: good\ndescription: 'Good skill. Use when testing.'\n"
        "triggers: [\"good\"]\n---\n", encoding="utf-8")
    assert module.check_frontmatter(good.read_text(encoding="utf-8"), good) == []
    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    bad = bad_dir / "SKILL.md"
    bad.write_text(
        "---\nname: good\ndescription: 'Good skill. Use when testing.'\n"
        "unknown_field: value\n---\n", encoding="utf-8")
    findings = module.check_frontmatter(bad.read_text(encoding="utf-8"), bad)
    assert any("unknown_field" in f["title"] for f in findings)


def test_shipped_skills_pass_quick_validate():
    shipped = sorted((ROOT / "skills").glob("*/SKILL.md"))
    assert len(shipped) == 48
    for path in shipped:
        proc = subprocess.run(
            [sys.executable, str(QUICK_VALIDATE), str(path.parent)],
            capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=60)
        data = json.loads(proc.stdout)
        assert data["ok"], f"{path.parent.name}: {data.get('errors')}"


def test_shipped_skills_have_no_path_frontmatter_findings():
    module = _load("scan_path_standards", PATH_STANDARDS)
    shipped = sorted((ROOT / "skills").glob("*/SKILL.md"))
    assert len(shipped) == 48
    for path in shipped:
        findings = module.scan_skill(path.parent, skip_fenced=True)["findings"]
        bad = [f for f in findings if f["category"] == "frontmatter"]
        assert not bad, f"{path.parent.name}: {bad}"
