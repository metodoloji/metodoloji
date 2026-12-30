"""E-617: a ratified STRUCT declaration must name a QR id.

The bench `scripts/bench/bench_structural_ratification.py` is the measured
contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_structural_ratification as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_write_gate_refuses_unreviewed_ratified(results):
    assert results[0]["ok"], results[0]
    assert results[1]["ok"], results[1]


def test_write_gate_allows_real_ratification_and_declared(results):
    assert results[2]["ok"], results[2]
    assert results[3]["ok"], results[3]


def test_story_gate_refuses_unreviewed_ratified(results):
    assert results[4]["ok"], results[4]
    assert results[5]["ok"], results[5]


def test_story_gate_accepts_real_ratification(results):
    assert results[6]["ok"], results[6]
