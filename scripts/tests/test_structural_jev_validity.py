"""E-626: JEV reads a STRUCT declaration's Scope only when the gates accept it.

The bench `scripts/bench/bench_structural_jev_validity.py` is the measured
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

import bench_structural_jev_validity as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


@pytest.mark.parametrize("index", [0, 1, 2, 3, 4])
def test_invalid_declarations_give_no_scope(results, index):
    assert results[index]["ok"], results[index]


def test_valid_declarations_still_supply_scope(results):
    assert results[5]["ok"], results[5]
    assert results[6]["ok"], results[6]
    assert results[7]["ok"], results[7]
