"""E-619: a ratified STRUCT declaration must name a QR record that exists.

The bench `scripts/bench/bench_structural_qr_resolution.py` is the measured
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

import bench_structural_qr_resolution as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_missing_qr_record_is_refused(results):
    assert results[0]["ok"], results[0]
    assert results[1]["ok"], results[1]


def test_existing_qr_record_is_accepted(results):
    assert results[2]["ok"], results[2]
    assert results[3]["ok"], results[3]


def test_slugged_qr_record_resolves(results):
    assert results[4]["ok"], results[4]


def test_duplicate_qr_record_is_refused(results):
    assert results[5]["ok"], results[5]


def test_declared_needs_no_qr_record(results):
    assert results[6]["ok"], results[6]
