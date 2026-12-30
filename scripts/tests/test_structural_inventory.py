"""E-615: STRUCT declarations are visible in project state and orient.

The bench `scripts/bench/bench_structural_inventory.py` is the measured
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

import bench_structural_inventory as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_state_inventory_counts_struct(results):
    assert results[0]["ok"], results[0]


def test_template_ignored_and_slug_counted(results):
    assert results[1]["ok"], results[1]


def test_orient_json_agrees_with_state(results):
    assert results[2]["ok"], results[2]


def test_orient_text_names_struct(results):
    assert results[3]["ok"], results[3]


def test_session_start_reports_struct(results):
    assert results[4]["ok"], results[4]


def test_empty_project_has_no_struct_key(results):
    assert results[5]["ok"], results[5]
