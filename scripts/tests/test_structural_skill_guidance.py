"""E-631: shipped skill and command guidance states the enforced STRUCT rules.

The bench `scripts/bench/bench_structural_skill_guidance.py` is the measured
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

import bench_structural_skill_guidance as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


@pytest.mark.parametrize("index", range(len(bench.PROBES)))
def test_skill_guidance_states_enforced_rules(results, index):
    assert results[index]["ok"], results[index]
