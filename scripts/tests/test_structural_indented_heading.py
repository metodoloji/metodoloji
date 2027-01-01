"""E-644: an indented ATX heading still carries the declaration identity.

The bench `scripts/bench/bench_structural_indented_heading.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_structural_indented_heading as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


@pytest.mark.parametrize("index", [0, 1, 2, 3, 4, 8])
def test_indented_mismatched_heading_is_refused(results, index):
    assert results[index]["ok"], results[index]


@pytest.mark.parametrize("index", [5, 6, 7, 9])
def test_matching_and_code_block_headings_still_work(results, index):
    assert results[index]["ok"], results[index]
