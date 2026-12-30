"""E-624: only an active top-level STRUCT declaration backs a story or scope.

The bench `scripts/bench/bench_structural_active_directory.py` is the measured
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

import bench_structural_active_directory as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_archived_only_declaration_is_refused(results):
    assert results[0]["ok"], results[0]
    assert results[1]["ok"], results[1]


def test_active_declaration_wins_over_archived_duplicate(results):
    assert results[2]["ok"], results[2]


def test_duplicate_active_declarations_still_ambiguous(results):
    assert results[3]["ok"], results[3]


def test_active_declaration_still_backs_story(results):
    assert results[4]["ok"], results[4]


def test_jev_scope_uses_active_directory_only(results):
    assert results[5]["ok"], results[5]
    assert results[6]["ok"], results[6]
