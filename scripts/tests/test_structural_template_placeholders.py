"""E-632: unfilled template placeholders in STRUCT fields do not grant scope.

The bench `scripts/bench/bench_structural_template_placeholders.py` is the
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

import bench_structural_template_placeholders as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


@pytest.mark.parametrize("index", [0, 1, 2, 3, 4, 7])
def test_placeholder_fields_are_refused(results, index):
    assert results[index]["ok"], results[index]


@pytest.mark.parametrize("index", [5, 6])
def test_real_declarations_still_work(results, index):
    assert results[index]["ok"], results[index]
