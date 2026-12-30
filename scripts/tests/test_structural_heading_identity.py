"""E-627: a STRUCT declaration's heading id must match its filename id.

The bench `scripts/bench/bench_structural_heading_identity.py` is the measured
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

import bench_structural_heading_identity as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


@pytest.mark.parametrize("index", [0, 1, 2, 3])
def test_mismatched_and_placeholder_headings_are_refused(results, index):
    assert results[index]["ok"], results[index]


@pytest.mark.parametrize("index", [4, 5, 6, 7])
def test_matching_and_minimal_declarations_still_work(results, index):
    assert results[index]["ok"], results[index]
