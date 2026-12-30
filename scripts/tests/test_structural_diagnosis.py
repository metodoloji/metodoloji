"""E-613: a rejected STRUCT declaration names itself and the accepted format,
and a denied non-measurable write offers the Structural Scope remedy.

The bench `scripts/bench/bench_structural_diagnosis.py` is the measured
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

import bench_structural_diagnosis as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_valid_declaration_allows_with_warning(results):
    assert results[0]["ok"], results[0]


def test_frontmatter_declaration_names_format(results):
    assert results[1]["ok"], results[1]


def test_draft_status_named(results):
    assert results[2]["ok"], results[2]


def test_short_justification_length_named(results):
    assert results[3]["ok"], results[3]


def test_deny_offers_structural_remedy(results):
    assert results[4]["ok"], results[4]
    assert results[5]["ok"], results[5]


def test_bench_deny_excludes_structural_remedy(results):
    assert results[6]["ok"], results[6]
