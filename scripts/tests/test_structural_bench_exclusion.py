"""E-621: a STRUCT Scope may never claim a measurement bench path.

The bench `scripts/bench/bench_structural_bench_exclusion.py` is the measured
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

import bench_structural_bench_exclusion as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_bench_scope_is_refused_by_write_helper(results):
    assert results[0]["ok"], results[0]
    assert results[1]["ok"], results[1]


def test_bench_scope_is_refused_by_story_gate(results):
    assert results[2]["ok"], results[2]
    assert results[3]["ok"], results[3]


def test_bench_write_still_denied(results):
    assert results[4]["ok"], results[4]


def test_valid_src_declaration_still_allowed(results):
    assert results[5]["ok"], results[5]
    assert results[6]["ok"], results[6]


def test_mixed_scope_is_refused(results):
    assert results[7]["ok"], results[7]
