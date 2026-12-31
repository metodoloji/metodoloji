"""E-639: project config cannot advertise a gate mode the engine ignores.

The bench `scripts/bench/bench_config_enforcement_authority.py` is the measured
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

import bench_config_enforcement_authority as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


@pytest.mark.parametrize("index", range(12))
def test_config_enforcement_authority_probes(results, index):
    assert results[index]["ok"], results[index]
