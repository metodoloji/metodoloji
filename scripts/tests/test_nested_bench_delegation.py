"""A bench that spawns another bench must delegate the pytest suite.

`run_all.py` leaves the whole pytest suite to the dedicated test job and passes
`--skip-suite` to any bench that declares it. A nested spawn kept its own bare
invocation, so `bench_rename_retirement.py` re-ran the suite the runner skips:
689s of its 816s, and one `run_all` under load crossed the 900s budget and went
RED while every claim was green (E-279).

The rule has one owner — `run_all.delegation_args` — which asks the TARGET's
own argparse declaration. These tests pin that owner and the spawn path that
consults it; the bench `bench_nested_bench_delegation.py` carries the full
closed set (including the suite trap the pre-fix tree fails).
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import sys

BENCH_DIR = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import run_all  # noqa: E402

DECLARING = """\
import argparse
p = argparse.ArgumentParser()
p.add_argument("--skip-suite", action="store_true")
p.parse_args()
"""

PLAIN = """\
import argparse
p = argparse.ArgumentParser()
p.add_argument("--other", action="store_true")
p.parse_args()
"""


def _bench(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def test_delegation_args_asks_the_targets_own_declaration(tmp_path):
    declaring = _bench(tmp_path, "bench_declaring.py", DECLARING)
    plain = _bench(tmp_path, "bench_plain.py", PLAIN)
    assert run_all.delegation_args(declaring) == ["--skip-suite"]
    assert run_all.delegation_args(plain) == []


def test_every_shipped_bench_agrees_with_its_own_declaration():
    """The census, over the glob population — a new bench joins by existing."""
    population = sorted(BENCH_DIR.glob("bench_*.py"))
    assert population
    wrong = []
    for path in population:
        declared = "--skip-suite" in path.read_text(encoding="utf-8", errors="replace")
        if (run_all.delegation_args(path) == ["--skip-suite"]) != declared:
            wrong.append(path.name)
    assert not wrong, f"flag and declaration disagree for {wrong}"


def test_the_retirement_spawner_hands_the_flag_to_a_declaring_target(tmp_path):
    """`_run` is the real spawn path; the target records the argv it received."""
    tree = tmp_path / "tree"
    bench = tree / "scripts" / "bench"
    bench.mkdir(parents=True)
    (bench / "run_all.py").write_text((BENCH_DIR / "run_all.py").read_text(
        encoding="utf-8"), encoding="utf-8")
    (bench / "bench_rename_retirement.py").write_text(
        (BENCH_DIR / "bench_rename_retirement.py").read_text(encoding="utf-8"),
        encoding="utf-8")
    (bench / "zz_target.py").write_text(
        "import argparse, json, os, sys\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--skip-suite', action='store_true')\n"
        "p.parse_args()\n"
        "with open(os.environ['ARGV_LOG'], 'w', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(sys.argv[1:]))\n", encoding="utf-8")

    spec = importlib.util.spec_from_file_location(
        "spawner_under_test", bench / "bench_rename_retirement.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    log = tmp_path / "argv.json"
    old = os.environ.get("ARGV_LOG")
    os.environ["ARGV_LOG"] = str(log)
    try:
        module._run(tree, "zz_target.py")
    finally:
        if old is None:
            os.environ.pop("ARGV_LOG", None)
        else:
            os.environ["ARGV_LOG"] = old
    assert json.loads(log.read_text(encoding="utf-8")) == ["--skip-suite"]


def test_the_spawner_never_hands_a_flag_the_target_rejects(tmp_path):
    """Passing `--skip-suite` to a bench that does not declare it would crash."""
    tree = tmp_path / "tree"
    bench = tree / "scripts" / "bench"
    bench.mkdir(parents=True)
    (bench / "run_all.py").write_text((BENCH_DIR / "run_all.py").read_text(
        encoding="utf-8"), encoding="utf-8")
    (bench / "bench_rename_retirement.py").write_text(
        (BENCH_DIR / "bench_rename_retirement.py").read_text(encoding="utf-8"),
        encoding="utf-8")
    (bench / "zz_target.py").write_text(PLAIN, encoding="utf-8")

    spec = importlib.util.spec_from_file_location(
        "spawner_plain_under_test", bench / "bench_rename_retirement.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    proc = module._run(tree, "zz_target.py")
    assert proc.returncode == 0, proc.stderr


def test_the_spawner_and_the_runner_accept_the_flag_they_receive(tmp_path):
    """`run_all --skip-full-suite` passes the flag; the bench must not crash."""
    import subprocess

    for name in ("bench_rename_retirement.py",
                 "bench_nested_bench_delegation.py"):
        proc = subprocess.run(
            [sys.executable, str(BENCH_DIR / name), "--help"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, stdin=subprocess.DEVNULL)
        assert proc.returncode == 0, proc.stderr
        assert "--skip-suite" in proc.stdout, name
