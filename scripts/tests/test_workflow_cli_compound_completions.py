"""E-544: announce every workflow CLI completion in a compound command.

The bench `scripts/bench/bench_workflow_cli_compound_completions.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_cli_compound_completions as bench  # noqa: E402


def test_compound_two_stages_announce_full_chain(tmp_path):
    ok, detail = bench._probe_compound_two_stages_announce_full_chain(tmp_path)
    assert ok, detail


def test_compound_two_runs_both_announced(tmp_path):
    ok, detail = bench._probe_compound_two_runs_both_announced(tmp_path)
    assert ok, detail


def test_success_then_refusal_announces_success(tmp_path):
    ok, detail = bench._probe_success_then_refusal_announces_success(tmp_path)
    assert ok, detail


def test_hidden_compound_same_run_full_chain(tmp_path):
    ok, detail = bench._probe_hidden_compound_same_run_full_chain(tmp_path)
    assert ok, detail


def test_hidden_compound_two_runs_both_announced(tmp_path):
    ok, detail = bench._probe_hidden_compound_two_runs_both_announced(tmp_path)
    assert ok, detail


def test_equals_stage_forms_with_trailing_status(tmp_path):
    ok, detail = bench._probe_equals_stage_forms_with_trailing_status(tmp_path)
    assert ok, detail
