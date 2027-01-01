"""The landing page contract and Hallmark floor stay real, local and clean.

The bench `scripts/bench/bench_landing_page.py` is the measured contract; these
tests pin the same probes on the live tree.
"""

from __future__ import annotations

import pathlib
import sys

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_landing_page as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


@pytest.mark.parametrize("index", range(15))
def test_landing_page_contract(results, index):
    assert results[index]["ok"], results[index]
