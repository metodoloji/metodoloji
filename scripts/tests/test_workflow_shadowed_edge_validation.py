"""E-551: shadowed-edge and end-edge condition validation.

The bench `scripts/bench/bench_workflow_shadowed_edge_validation.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_shadowed_edge_validation as bench  # noqa: E402


def test_shadowed_default_refused(tmp_path):
    ok, detail = bench._probe_shadowed_default_refused(tmp_path)
    assert ok, detail


def test_always_true_conditions_shadow(tmp_path):
    ok, detail = bench._probe_always_true_conditions_shadow(tmp_path)
    assert ok, detail


def test_end_edge_condition_validation(tmp_path):
    ok, detail = bench._probe_end_edge_condition_validation(tmp_path)
    assert ok, detail


def test_create_refuses_and_fixed_order_runs(tmp_path):
    ok, detail = bench._probe_create_refuses_and_fixed_order_runs(tmp_path)
    assert ok, detail


def test_ordered_branch_fires_once(tmp_path):
    ok, detail = bench._probe_ordered_branch_fires_once(tmp_path)
    assert ok, detail


def test_refusals_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_refusals_deterministic_isolated(tmp_path)
    assert ok, detail
