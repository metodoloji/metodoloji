"""E-630: a top table-row QR verdict beats later mechanical Status bullets.

The bench `scripts/bench/bench_structural_qr_table_row.py` is the measured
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

import bench_structural_qr_table_row as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


@pytest.mark.parametrize("index", range(8))
def test_table_row_verdict_is_read_by_position(results, index):
    assert results[index]["ok"], results[index]
