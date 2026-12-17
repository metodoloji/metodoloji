"""E-323: scripts lint reads shipped scripts and suite test names."""

from __future__ import annotations

import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCANNER = ROOT / "skills" / "workflow-builder" / "scripts" / "scan-scripts.py"


def _load():
    spec = importlib.util.spec_from_file_location("scan_scripts", SCANNER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_shipped_python_scripts_have_no_dependency_findings(tmp_path):
    module = _load()
    shipped = sorted((ROOT / "skills").glob("*/scripts/*.py"))
    assert shipped
    for path in shipped:
        findings = module.scan_python_script(
            path, f"scripts/{path.name}")
        deps = [f for f in findings if f["category"] == "dependencies"]
        assert not deps, f"{path}: {deps}"


def test_install_references_are_still_flagged(tmp_path):
    module = _load()
    for name, body in {
        "pip.py": 'import os\nsubprocess.run("pip install x", shell=True)\n',
        "pip3.py": "import os\n# pip3 install x\n",
        "req.py": "import os\n# -r requirements.txt\n",
    }.items():
        path = tmp_path / name
        path.write_text(body, encoding="utf-8")
        findings = module.scan_python_script(path, name)
        assert any("install reference" in f.get("title", "")
                   for f in findings), name


def test_suffixed_test_names_are_recognized(tmp_path):
    module = _load()
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    script = tmp_path / "foo.py"
    script.write_text("import os\n", encoding="utf-8")
    assert module.has_unit_test(script, tests_dir) is False
    (tests_dir / "test_foo_extra.py").write_text("", encoding="utf-8")
    assert module.has_unit_test(script, tests_dir) is True
