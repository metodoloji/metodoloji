#!/usr/bin/env python3
"""bench_scripts_lint_shipped — does scripts lint read shipped scripts and tests?

    python3 scripts/bench/bench_scripts_lint_shipped.py --samples docs/experiments/E-323/raw/samples.jsonl
    python3 scripts/bench/bench_scripts_lint_shipped.py --broken   # rule-7 control

The scripts scanner flagged its own rule text as a dependency-install
violation, missed suite tests whose file name extends the script stem
(test_run_evals_core.py), and four shipped scripts carried no PEP 723 block.
The scanner now matches install commands with regexes that do not match its
own description, accepts suffixed suite names, and all shipped scripts carry
PEP 723 metadata.

Closed set — three probes:

  1. dependency rule: all shipped Python scripts have no dependency finding;
     fixtures with pip install, pip3 install and a requirements reference are
     flagged; the scanner's own source is clean
  2. test detection: suffixed suite names count on shipped and fixture skills;
     a missing test or an unrelated test name is still reported
  3. preserved invariants: syntax error, input(), missing PEP 723 and shell
     missing shebang are still flagged

`--broken` runs the same probes against CONTROL_BASE 3f58fc5, which lacks this
fix: probes 1 and 2 fail there, while the preserved invariant probe 3 passes
on both arms.

The metric is `scripts_lint_shipped_precision`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "scripts_lint_shipped_precision == 1.0"
CONTROL_BASE = "3f58fc5"

PROBE_NAMES = (
    "dependency rule flags install refs and shipped scripts are clean",
    "suffixed unit-test names count and missing tests are still reported",
    "preserved invariants: syntax, input(), PEP 723 and shell shebang checks",
)

SCANNER_REL = pathlib.Path("skills/workflow-builder/scripts/scan-scripts.py")


def _load_scanner(tree: pathlib.Path):
    scanner = tree / SCANNER_REL
    spec = importlib.util.spec_from_file_location("scan_scripts_target", scanner)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _shipped_scripts(tree: pathlib.Path) -> list[pathlib.Path]:
    return sorted(p for p in (tree / "skills").glob("*/scripts/*.py"))


def _fixture(tmp: pathlib.Path, name: str, body: str) -> pathlib.Path:
    path = tmp / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def _probes(tree: pathlib.Path) -> list[dict]:
    module = _load_scanner(tree)
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="scripts-lint-shipped-"))
    try:
        shipped = _shipped_scripts(tree)
        shipped_dep_bad = []
        for path in shipped:
            rel = f"scripts/{path.name}"
            findings = module.scan_python_script(path, rel)
            if [f for f in findings if f["category"] == "dependencies"]:
                shipped_dep_bad.append(path.parent.parent.name + "/" + path.name)

        self_findings = module.scan_python_script(
            tree / SCANNER_REL, "scripts/scan-scripts.py")
        self_dep = [f for f in self_findings if f["category"] == "dependencies"]

        install_title = "install reference"
        pip_fixture = _fixture(
            tmp / "deps" / "a.py", "a.py",
            'import os\nsubprocess.run("pip install requests", shell=True)\n')
        pip3_fixture = _fixture(
            tmp / "deps" / "b.py", "b.py", "import os\n# pip3 install requests\n")
        req_fixture = _fixture(
            tmp / "deps" / "c.py", "c.py", "import os\n# -r requirements.txt\n")

        def flagged(path: pathlib.Path) -> bool:
            return any(install_title in f.get("title", "")
                       for f in module.scan_python_script(path, path.name))

        add(PROBE_NAMES[0],
            bool(shipped) and not shipped_dep_bad and not self_dep
            and flagged(pip_fixture) and flagged(pip3_fixture)
            and flagged(req_fixture),
            f"shipped_n={len(shipped)} shipped_dep_bad={shipped_dep_bad[:4]} "
            f"self_dep={len(self_dep)} fixtures_flagged="
            f"{flagged(pip_fixture)}/{flagged(pip3_fixture)}/{flagged(req_fixture)}")

        has_unit_test = getattr(module, "has_unit_test", None)
        run_evals = tree / "skills" / "eval-runner" / "scripts" / "run_evals.py"
        run_evals_tests = run_evals.parent / "tests"
        shipped_test_ok = bool(has_unit_test and has_unit_test(run_evals, run_evals_tests))

        tests_dir = tmp / "testsuite" / "tests"
        tests_dir.mkdir(parents=True)
        foo = _fixture(tmp / "testsuite" / "foo.py", "foo.py", "import os\n")
        bar = _fixture(tmp / "testsuite" / "bar.py", "bar.py", "import os\n")
        (tests_dir / "test_foo_extra.py").write_text("", encoding="utf-8")
        (tests_dir / "test_other.py").write_text("", encoding="utf-8")
        suffix_ok = bool(has_unit_test and has_unit_test(foo, tests_dir))
        missing_still_flagged = bool(
            has_unit_test and not has_unit_test(bar, tests_dir))
        add(PROBE_NAMES[1],
            shipped_test_ok and suffix_ok and missing_still_flagged,
            f"shipped_run_evals_test={shipped_test_ok} suffix_fixture={suffix_ok} "
            f"missing_still_flagged={missing_still_flagged}")

        syntax = _fixture(tmp / "inv" / "syntax.py", "syntax.py", "def broken(:\n")
        interactive = _fixture(
            tmp / "inv" / "ask.py", "ask.py", "answer = input('x?')\n")
        no_pep = _fixture(
            tmp / "inv" / "nopep.py", "nopep.py",
            "import os, sys, json, argparse\nprint(json.dumps({}))\nsys.exit(0)\n")
        shell = _fixture(tmp / "inv" / "run.sh", "run.sh", "echo hi\n")

        syntax_cats = {f["category"] for f in module.scan_python_script(syntax, "syntax.py")}
        interactive_cats = {f["category"] for f in module.scan_python_script(interactive, "ask.py")}
        nopep_titles = [f["title"] for f in module.scan_python_script(no_pep, "nopep.py")]
        shell_cats = {f["category"] for f in module.scan_shell_script(shell, "run.sh")}
        add(PROBE_NAMES[2],
            "error-handling" in syntax_cats
            and "agentic-design" in interactive_cats
            and any("PEP 723" in t for t in nopep_titles)
            and "portability" in shell_cats,
            f"syntax={sorted(syntax_cats)} interactive={sorted(interactive_cats)} "
            f"no_pep={len(nopep_titles)} shell={sorted(shell_cats)}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: run the probes against CONTROL_BASE")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()

    base_root = None
    try:
        if args.broken:
            base_root = _base_tree(pathlib.Path(
                tempfile.mkdtemp(prefix="scripts-lint-shipped-base-")))
            target = base_root
        else:
            target = ROOT
        results = _probes(target)
    finally:
        if base_root is not None:
            shutil.rmtree(base_root, ignore_errors=True)

    if args.samples:
        path = pathlib.Path(args.samples)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for item in results:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    ok = sum(1 for r in results if r["ok"])
    n = len(results)
    for r in results:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"scripts_lint_shipped_precision={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
