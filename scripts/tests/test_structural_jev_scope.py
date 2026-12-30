"""E-620: JEV story advisory resolves STRUCT scopes like the gates.

The bench `scripts/bench/bench_structural_jev_scope.py` is the measured
contract; these tests pin the same probes on the live scripts.
"""

from __future__ import annotations

import pathlib
import sys

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_structural_jev_scope as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_exact_declaration_supplies_scope(results):
    assert results[0]["ok"], results[0]


def test_slugged_declaration_supplies_scope(results):
    assert results[1]["ok"], results[1]


def test_multiline_scope_resolves(results):
    assert results[2]["ok"], results[2]
    assert results[3]["ok"], results[3]


def test_backticked_scope_is_stripped(results):
    assert results[4]["ok"], results[4]


def test_duplicate_and_missing_resolve_to_no_scope(results):
    assert results[5]["ok"], results[5]
    assert results[6]["ok"], results[6]


def test_story_code_scope_still_wins(results):
    assert results[7]["ok"], results[7]
