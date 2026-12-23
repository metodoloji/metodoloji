"""E-479: create-record gate hints shell-quote anchored script, record, and root.

The bench `scripts/bench/bench_create_record_gate_hint_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_create_record_gate_hint_quoting_root_anchoring as bench  # noqa: E402


def test_experiment_draft_prints_exact_quoted_anchored_commands(tmp_path):
    ok, detail = bench._probe_experiment(tmp_path)
    assert ok, detail


def test_contract_draft_prints_exact_quoted_anchored_commands(tmp_path):
    ok, detail = bench._probe_contract(tmp_path)
    assert ok, detail


def test_printed_preview_runs_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_preview_runs_elsewhere(tmp_path)
    assert ok, detail


def test_decision_and_verify_run_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_decision_and_verify(tmp_path)
    assert ok, detail


def test_relative_source_and_non_gate_surfaces(tmp_path):
    ok, detail = bench._probe_relative_source_and_non_gate(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
