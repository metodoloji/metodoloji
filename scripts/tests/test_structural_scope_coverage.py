"""E-622: commit scope coverage honors valid STRUCT declarations.

The bench `scripts/bench/bench_structural_scope_coverage.py` is the measured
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

import bench_structural_scope_coverage as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_uncovered_edit_is_still_a_miss(results):
    assert results[0]["ok"], results[0]


def test_valid_declarations_clear_miss(results):
    assert results[1]["ok"], results[1]
    assert results[2]["ok"], results[2]


def test_invalid_or_unrelated_declarations_keep_miss(results):
    assert results[3]["ok"], results[3]
    assert results[4]["ok"], results[4]
    assert results[5]["ok"], results[5]


def test_uncovered_warning_offers_structural_remedy(results):
    assert results[6]["ok"], results[6]
