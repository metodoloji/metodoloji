"""The runner must know which direction is a pass, and a bench must say so.

`run_all.py` judged every aggregate with one rule: `rate >= 1.0` is green. That
is right for an accuracy bench and exactly backwards for a bench that measures a
DEFECT rate — `bench_freshness` and `bench_workflow_evidence` print rates whose
0.0 is perfect. Both were filed red in every CI run while measuring 0.0 on every
arm, and nobody looked, because a permanently red job reports nothing (E-162).

The fix is a declaration the bench owns (`BENCH_VERDICT`, mirroring the
`META_BENCH` precedent, so the runner keeps no hand-kept list — E-039): "higher
is better" (the default) or "lower is better". With a declaration EVERY
aggregate is judged; without one the shipped summary convention stands — the
last line is the claim (a committed record, E-247, says so).

These tests drive `run_one` through a fake subprocess, so they measure the
runner's own decision rather than restate it.
"""

from __future__ import annotations

import pathlib
import sys

BENCH_DIR = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import run_all  # noqa: E402


def _judge(tmp_path, body, output):
    """Write a throwaway bench, make its run print `output`, and judge it."""
    path = tmp_path / "bench_fake.py"
    path.write_text(body, encoding="utf-8")

    class _Done:
        returncode = 0
        stdout = output
        stderr = ""

    original = run_all.subprocess.run
    run_all.subprocess.run = lambda argv, **kwargs: _Done()
    try:
        return run_all.run_one(path, tmp_path / "s.jsonl")
    finally:
        run_all.subprocess.run = original


def test_a_lower_is_better_bench_at_zero_is_green(tmp_path):
    res = _judge(
        tmp_path,
        'BENCH_VERDICT = "all-lower"\nprint("x")\n',
        "stale_delivery_rate=0.0000 (0/8)\nfalse_alarm_rate=0.0000 (0/8)\n")
    assert res["status"] == "ok", res["detail"]


def test_a_lower_is_better_bench_fails_on_any_nonzero_line(tmp_path):
    """Every aggregate is the claim, not just the last one."""
    res = _judge(
        tmp_path,
        'BENCH_VERDICT = "all-lower"\nprint("x")\n',
        "stale_delivery_rate=0.0000 (0/8)\nfalse_alarm_rate=0.1250 (1/8)\n")
    assert res["status"] == "fail", res["detail"]
    assert "false_alarm_rate" in res["detail"]


def test_a_declaration_judges_every_line_even_when_the_last_passes(tmp_path):
    """`all-higher` with a failing FIRST line is red, though the last is 1.0."""
    res = _judge(
        tmp_path,
        'BENCH_VERDICT = "all-higher"\nprint("x")\n',
        "a_accuracy=0.5000 (1/2)\nb_accuracy=1.0000 (2/2)\n")
    assert res["status"] == "fail", res["detail"]
    assert "a_accuracy" in res["detail"]


def test_without_a_declaration_the_last_aggregate_is_the_claim(tmp_path):
    """The shipped convention (E-247): a committed record claims it."""
    res = _judge(tmp_path, "print('x')\n",
                 "probe_rate=0.0000 (0/4)\nprobe_rate=1.0000 (4/4)\n")
    assert res["status"] == "ok", res["detail"]
    res = _judge(tmp_path, "print('x')\n",
                 "probe_rate=1.0000 (4/4)\nprobe_rate=0.5000 (2/4)\n")
    assert res["status"] == "fail", res["detail"]


def test_a_single_aggregate_needs_no_declaration(tmp_path):
    assert _judge(tmp_path, "print('x')\n",
                  "probe_accuracy=1.00 (4/4)\n")["status"] == "ok"


def test_an_unknown_direction_is_refused_not_ignored(tmp_path):
    """A typo must be loud: treating it as 'no declaration' restores the bug."""
    res = _judge(tmp_path, 'BENCH_VERDICT = "lower"\nprint("x")\n',
                 "stale_delivery_rate=0.0000 (0/8)\n")
    assert res["status"] == "fail", res["detail"]
    assert "BENCH_VERDICT" in res["detail"]


def test_every_shipped_declaration_names_a_known_direction():
    """Derived over the population: a typo in any bench is caught here."""
    known = set(run_all.VERDICT_DIRECTIONS)
    bad = []
    for path in run_all.benches():
        declared = run_all.declared_verdict(path)
        if declared and declared not in known:
            bad.append(f"{path.name}: {declared!r}")
    assert not bad, bad
