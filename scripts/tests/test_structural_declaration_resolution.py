"""E-616: the story gate resolves STRUCT declarations by record id.

The bench `scripts/bench/bench_structural_declaration_resolution.py` is the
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

import bench_structural_declaration_resolution as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_exact_declaration_resolves(results):
    assert results[0]["ok"], results[0]


def test_slugged_declaration_resolves(results):
    assert results[1]["ok"], results[1]


def test_slugged_declaration_is_validated(results):
    assert results[2]["ok"], results[2]
    assert results[3]["ok"], results[3]


def test_duplicate_id_is_ambiguous(results):
    assert results[4]["ok"], results[4]


def test_missing_declaration_refused(results):
    assert results[5]["ok"], results[5]


def test_write_gate_parity(results):
    assert results[6]["ok"], results[6]
