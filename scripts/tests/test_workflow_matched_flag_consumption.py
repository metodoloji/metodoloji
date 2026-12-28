"""E-581: matched-clause branch flag consumption.

The bench `scripts/bench/bench_workflow_matched_flag_consumption.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_matched_flag_consumption as bench  # noqa: E402


def test_any_branch_consumes_only_matched_clause(tmp_path):
    ok, detail = bench._probe_any_branch_consumes_only_matched_clause(tmp_path)
    assert ok, detail


def test_nested_branch_clears_only_holding_clauses(tmp_path):
    ok, detail = bench._probe_nested_branch_clears_only_holding_clauses(tmp_path)
    assert ok, detail


def test_single_and_default_consumption_contract(tmp_path):
    ok, detail = bench._probe_single_and_default_consumption_contract(tmp_path)
    assert ok, detail


def test_both_any_clauses_consumed_and_flag_after_branch(tmp_path):
    ok, detail = bench._probe_both_any_clauses_consumed_and_flag_after_branch(tmp_path)
    assert ok, detail


def test_end_edges_and_broken_runs(tmp_path):
    ok, detail = bench._probe_end_edges_and_broken_runs(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail
