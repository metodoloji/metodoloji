"""Determinism bench tests for the E-256 routing contract."""

from __future__ import annotations

import pathlib
import sys

BENCH = pathlib.Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))

import bench_jev_routing as bench  # noqa: E402


def test_normal_replay_agrees_on_every_draft():
    fixtures = bench.load(bench.DEFAULT_FIXTURES)
    answers = {row["id"]: row["answers"] for row in bench.load(bench.DEFAULT_ANSWERS)}
    good, total = bench.run(fixtures, answers, broken=False, samples=None)
    assert (good, total) == (40, 40)


def test_broken_arm_disagrees_on_one_draft():
    fixtures = bench.load(bench.DEFAULT_FIXTURES)
    answers = {row["id"]: row["answers"] for row in bench.load(bench.DEFAULT_ANSWERS)}
    good, total = bench.run(fixtures, answers, broken=True, samples=None)
    assert (good, total) == (39, 40)
