"""E-552: conditional `end` edges obey their `when` condition.

The bench `scripts/bench/bench_workflow_conditional_end_edge.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_conditional_end_edge as bench  # noqa: E402


def test_false_condition_advances(tmp_path):
    ok, detail = bench._probe_false_condition_advances(tmp_path)
    assert ok, detail


def test_true_condition_ends(tmp_path):
    ok, detail = bench._probe_true_condition_ends(tmp_path)
    assert ok, detail


def test_composed_condition_on_end_edge(tmp_path):
    ok, detail = bench._probe_composed_condition_on_end_edge(tmp_path)
    assert ok, detail


def test_next_surface_reports_end_decision(tmp_path):
    ok, detail = bench._probe_next_surface_reports_end_decision(tmp_path)
    assert ok, detail


def test_validation_and_default_end(tmp_path):
    ok, detail = bench._probe_validation_and_default_end(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail
