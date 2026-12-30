"""E-618: the write gate recognizes only STRUCT record files, with unique ids.

The bench `scripts/bench/bench_structural_file_identity.py` is the measured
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

import bench_structural_file_identity as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_non_record_files_are_refused(results):
    assert results[0]["ok"], results[0]
    assert results[1]["ok"], results[1]


def test_duplicate_ids_are_refused(results):
    assert results[2]["ok"], results[2]


def test_valid_slugged_and_exact_still_allow(results):
    assert results[3]["ok"], results[3]
    assert results[4]["ok"], results[4]


def test_distinct_ids_still_allow(results):
    assert results[5]["ok"], results[5]
