"""The CI bench population must not silently drop a bench that measures itself.

`bench_consistency.py` carries 120 independent checks and is the only place
most of them run. `run_all.py --skip-full-suite` (what CI uses) classified it as
"re-measures the pytest suite" and removed it from the population entirely — so
the bench that detects doc/code drift was never executed in CI, and its red
verdict (one check failing for three weeks) could not report anything.

The fix keeps the derivation (no hand list): a bench that DECLARES
``--skip-suite`` stays in the population and is run with that flag; the suite
itself is still measured once, by the dedicated test job.
"""

from __future__ import annotations

import pathlib
import sys

BENCH_DIR = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import run_all  # noqa: E402


def _fake_bench(tmp_path, body):
    path = tmp_path / "bench_fake.py"
    path.write_text(body, encoding="utf-8")
    return path


def test_a_suite_running_bench_without_the_flag_is_skipped(tmp_path):
    path = _fake_bench(tmp_path, (
        "import subprocess, sys\n"
        "subprocess.run([sys.executable, '-m', 'pytest', '-q'])\n"))
    assert run_all._runs_full_suite(path)
    assert run_all._reruns_other_surfaces(path)


def test_a_suite_running_bench_that_declares_the_skip_flag_is_kept(tmp_path):
    """The whole point: declaring the flag keeps 119 other checks in CI."""
    path = _fake_bench(tmp_path, (
        "import argparse, subprocess, sys\n"
        "ap = argparse.ArgumentParser()\n"
        "ap.add_argument('--skip-suite', action='store_true')\n"
        "args = ap.parse_args()\n"
        "if not args.skip_suite:\n"
        "    subprocess.run([sys.executable, '-m', 'pytest', '-q'])\n"))
    assert run_all._accepts_suite_skip(path)
    assert not run_all._reruns_other_surfaces(path)


def test_a_meta_bench_is_still_skipped_whatever_it_declares(tmp_path):
    path = _fake_bench(tmp_path, (
        "META_BENCH = True\n"
        "import argparse\n"
        "argparse.ArgumentParser().add_argument('--skip-suite')\n"))
    assert run_all._reruns_other_surfaces(path)


def test_a_scoped_pytest_run_is_not_the_whole_suite(tmp_path):
    path = _fake_bench(tmp_path, (
        "import subprocess, sys\n"
        "subprocess.run([sys.executable, '-m', 'pytest', '-q', 'tests/a.py'])\n"))
    assert not run_all._runs_full_suite(path)


def test_the_shipped_population_keeps_bench_consistency():
    population = {p.name for p in run_all.benches()
                  if not run_all._reruns_other_surfaces(p)}
    assert "bench_consistency.py" in population, (
        "CI's bench job would again skip the consistency bench entirely")


def test_run_one_passes_the_flag_only_to_a_bench_that_declares_it(tmp_path):
    declaring = _fake_bench(tmp_path, "--skip-suite\nprint('x')\n")
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv

        class _Done:
            returncode = 0
            stdout = "fake_accuracy=1.00 (1/1)\n"
            stderr = ""
        return _Done()

    original = run_all.subprocess.run
    run_all.subprocess.run = fake_run
    try:
        run_all.run_one(declaring, tmp_path / "s.jsonl", skip_suite=True)
        assert "--skip-suite" in seen["argv"]
        silent = _fake_bench(tmp_path, "print('x')\n")
        run_all.run_one(silent, tmp_path / "s.jsonl", skip_suite=True)
        assert "--skip-suite" not in seen["argv"]
    finally:
        run_all.subprocess.run = original
