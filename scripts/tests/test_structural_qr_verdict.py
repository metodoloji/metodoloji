"""E-625: a ratified STRUCT declaration must name a QR record that is APPROVED.

The bench `scripts/bench/bench_structural_qr_verdict.py` is the measured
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

import bench_structural_qr_verdict as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_rejected_pending_and_missing_status_are_refused(results):
    assert results[0]["ok"], results[0]
    assert results[1]["ok"], results[1]
    assert results[2]["ok"], results[2]


def test_approved_qr_record_allows_write_and_story(results):
    assert results[3]["ok"], results[3]
    assert results[5]["ok"], results[5]


def test_story_gate_refuses_rejected_qr_record(results):
    assert results[4]["ok"], results[4]


def test_verdict_spellings_are_normalized(results):
    assert results[6]["ok"], results[6]
    assert results[7]["ok"], results[7]


def test_each_named_qr_must_be_approved(results):
    assert results[8]["ok"], results[8]
