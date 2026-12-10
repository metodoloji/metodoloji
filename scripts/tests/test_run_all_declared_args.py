"""A bench's bare invocation must measure the configuration it ships.

Six `bench_jev_*` benches were red in every CI run while measuring the right
code. Two separate defects, both "the instrument measured a world nobody
ships":

  * the answer fixture was never named, so the bench scored an EMPTY answer map
    (grade 0.70/0.33, dedupe 0.5) or refused outright (review, preflight,
    story: "no recorded answers");
  * the reader decides pass/fail against a documented threshold (`>= 0.80`,
    `>= 0.85`), while `run_all.py` required every printed aggregate to be 1.0.

The fix lets the bench DECLARE both facts in its own source — `BENCH_ARGS` for
the invocation, `BENCH_SELF_JUDGED` for "my exit code is the verdict" — so the
runner keeps no hand-kept list (E-039). Rejected experiment records keep their
own commands, so their replay is untouched.
"""

from __future__ import annotations

import pathlib
import sys

BENCH_DIR = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import run_all  # noqa: E402


def _bench(tmp_path, body):
    path = tmp_path / "bench_fake.py"
    path.write_text(body, encoding="utf-8")
    return path


def _run(path, tmp_path, returncode=0, stdout=""):
    class _Done:
        pass

    done = _Done()
    done.returncode = returncode
    done.stdout = stdout
    done.stderr = ""
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        return done

    original = run_all.subprocess.run
    run_all.subprocess.run = fake_run
    try:
        return run_all.run_one(path, tmp_path / "s.jsonl"), seen
    finally:
        run_all.subprocess.run = original


def test_declared_args_are_parsed_and_passed_through(tmp_path):
    path = _bench(tmp_path, (
        'BENCH_ARGS = ["--answers", "a.jsonl"]\n'
        "print('x')\n"))
    assert run_all.declared_args(path) == ["--answers", "a.jsonl"]
    _result, seen = _run(path, tmp_path, stdout="probe_accuracy=1.00 (1/1)\n")
    assert "--answers" in seen["argv"] and "a.jsonl" in seen["argv"]


def test_a_multiline_declaration_is_parsed(tmp_path):
    path = _bench(tmp_path, (
        'BENCH_ARGS = ["--fixtures", "f.json",\n'
        '              "--answers", "a.jsonl"]\n'
        "print('x')\n"))
    assert run_all.declared_args(path) == ["--fixtures", "f.json",
                                          "--answers", "a.jsonl"]


def test_a_malformed_declaration_is_refused_not_ignored(tmp_path):
    for body in ('BENCH_ARGS = "--answers a.jsonl"\n',
                 'BENCH_ARGS = [1, 2]\n',
                 'BENCH_ARGS = ["--samples", "elsewhere.jsonl"]\n'):
        path = _bench(tmp_path, body + "print('x')\n")
        try:
            run_all.declared_args(path)
        except ValueError:
            continue
        raise AssertionError(f"accepted a bad declaration: {body!r}")


def test_a_bad_declaration_fails_the_run_with_a_reason(tmp_path):
    path = _bench(tmp_path, "BENCH_ARGS = ['--samples', 'x']\nprint('x')\n")
    result, _seen = _run(path, tmp_path, stdout="probe_accuracy=1.00 (1/1)\n")
    assert result["status"] == "fail"
    assert "BENCH_ARGS" in result["detail"]


def test_a_self_judged_bench_passes_on_exit_zero(tmp_path):
    """`recall=0.875` beside PASS is a measurement, not a 1.0 claim."""
    path = _bench(tmp_path, (
        "BENCH_SELF_JUDGED = True\nprint('x')\n"))
    result, _seen = _run(path, tmp_path, returncode=0,
                         stdout="  recall=0.875 (7/8)\nPASS\n")
    assert result["status"] == "ok", result["detail"]
    assert result["detail"].startswith("self-judged")


def test_a_self_judged_bench_fails_on_a_nonzero_exit(tmp_path):
    path = _bench(tmp_path, "BENCH_SELF_JUDGED = True\nprint('x')\n")
    result, _seen = _run(path, tmp_path, returncode=2,
                         stdout="  recall=0.10 (1/8)\n  BELOW THRESHOLD\n")
    assert result["status"] == "fail", result["detail"]
    assert "BELOW THRESHOLD" in result["detail"]


def test_a_bench_that_does_not_self_judge_still_needs_1_0(tmp_path):
    """The control: the old rule is untouched for every other bench."""
    path = _bench(tmp_path, "print('x')\n")
    result, _seen = _run(path, tmp_path,
                         stdout="probe_accuracy=0.88 (7/8)\n")
    assert result["status"] == "fail", result["detail"]


def test_every_declared_argument_names_an_existing_fixture():
    """A renamed fixture would turn a green bench red for no product reason.

    Derived over the population: any argument that is a path to a file under
    `scripts/bench/fixtures/` must exist beside the tree the runner measures.
    """
    missing = []
    for path in run_all.benches():
        for arg in run_all.declared_args(path):
            if not arg.startswith("scripts/"):
                continue
            if not (run_all.ROOT / arg).is_file():
                missing.append(f"{path.name}: {arg}")
    assert not missing, missing


def test_the_self_judged_benches_are_the_ones_with_a_threshold():
    """Derived: a bench that prints a PASS/BELOW-THRESHOLD verdict declares it.

    Six jev benches print `  <metric>=…` followed by `PASS`/`FAIL` and decide
    by a documented threshold. A bench in that shape that does not declare
    `BENCH_SELF_JUDGED` would be judged by the runner's 1.0 rule instead.
    """
    offenders = []
    for path in run_all.benches():
        text = path.read_text(encoding="utf-8", errors="replace")
        decides_by_threshold = ("BELOW THRESHOLD" in text
                                or 'print("  " + ("PASS"' in text)
        if decides_by_threshold and not run_all.is_self_judged(path):
            offenders.append(path.name)
    assert not offenders, offenders
