"""E-646: fenced code blocks in a story are documentation, not STRUCT citations.

The bench `scripts/bench/bench_story_fenced_struct_refs.py` is the measured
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

import bench_story_fenced_struct_refs as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


@pytest.mark.parametrize("index", [0, 1, 2, 3, 4, 5, 7])
def test_fenced_examples_and_real_refusals_work(results, index):
    assert results[index]["ok"], results[index]


@pytest.mark.parametrize("index", [6, 8, 9])
def test_comment_and_plain_citations_still_work(results, index):
    assert results[index]["ok"], results[index]
