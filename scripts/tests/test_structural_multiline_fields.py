"""E-614: wrapped STRUCT fields are read as one field.

The bench `scripts/bench/bench_structural_multiline_fields.py` is the measured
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

import bench_structural_multiline_fields as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_wrapped_justification_allows(results):
    assert results[0]["ok"], results[0]


def test_wrapped_scope_covers(results):
    assert results[1]["ok"], results[1]


def test_wrapped_short_reports_joined_length(results):
    assert results[2]["ok"], results[2]


def test_unindented_line_ends_field(results):
    assert results[3]["ok"], results[3]


def test_single_line_still_works(results):
    assert results[4]["ok"], results[4]
