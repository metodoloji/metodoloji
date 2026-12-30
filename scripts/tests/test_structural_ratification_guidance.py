"""E-636: guidance states both halves of ratifying a STRUCT declaration.

The bench `scripts/bench/bench_structural_ratification_guidance.py` is the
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

import bench_structural_ratification_guidance as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


@pytest.mark.parametrize("index", range(len(bench.PROBES)))
def test_ratification_guidance_states_both_halves(results, index):
    assert results[index]["ok"], results[index]
