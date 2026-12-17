#!/usr/bin/env python3
"""Tests for scripts/scan-scripts.py — dependency rule and test detection.

Covers the dependency-install regex rule (no self-match on the scanner's own
rule text, pip/pip3/requirements still flagged) and unit-test recognition for
exact and suffixed suite names.
"""

from __future__ import annotations

import importlib.util
import pathlib

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1]
SCANNER = SCRIPTS_DIR / "scan-scripts.py"


def _load():
    spec = importlib.util.spec_from_file_location("scan_scripts", SCANNER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _py(tmp_path, name: str, body: str) -> pathlib.Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def test_scanner_does_not_flag_its_own_rule_text(tmp_path):
    module = _load()
    findings = module.scan_python_script(SCANNER, "scripts/scan-scripts.py")
    assert not [f for f in findings if f["category"] == "dependencies"]


def test_pip_pip3_and_requirements_references_are_flagged(tmp_path):
    module = _load()
    cases = {
        "a.py": 'import os\nsubprocess.run("pip install requests", shell=True)\n',
        "b.py": "import os\n# pip3 install requests\n",
        "c.py": "import os\n# -r requirements.txt\n",
    }
    for name, body in cases.items():
        findings = module.scan_python_script(_py(tmp_path, name, body), name)
        assert [f for f in findings if f["category"] == "dependencies"
                and "install reference" in f["title"]], name


def test_clean_script_has_no_dependency_install_finding(tmp_path):
    module = _load()
    path = _py(tmp_path, "clean.py", "import os\n# installs nothing\n")
    findings = module.scan_python_script(path, "clean.py")
    assert not [f for f in findings
                if "install reference" in f.get("title", "")]


def test_unit_test_detection_accepts_exact_and_suffixed_names(tmp_path):
    module = _load()
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    script = _py(tmp_path, "run_evals.py", "import os\n")
    (tests_dir / "test_run_evals_core.py").write_text("", encoding="utf-8")
    assert module.has_unit_test(script, tests_dir) is True

    exact = _py(tmp_path, "quick_validate.py", "import os\n")
    (tests_dir / "test_quick_validate.py").write_text("", encoding="utf-8")
    assert module.has_unit_test(exact, tests_dir) is True


def test_unit_test_detection_rejects_missing_or_unrelated_names(tmp_path):
    module = _load()
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    script = _py(tmp_path, "foo.py", "import os\n")
    assert module.has_unit_test(script, tests_dir) is False
    (tests_dir / "test_bar.py").write_text("", encoding="utf-8")
    assert module.has_unit_test(script, tests_dir) is False
