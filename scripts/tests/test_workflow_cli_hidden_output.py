"""E-543: workflow CLI mutations whose stdout was redirected or transformed.

The bench `scripts/bench/bench_workflow_cli_hidden_output.py` is the measured
contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_cli_hidden_output as bench  # noqa: E402


def test_redirected_final_complete_announces(tmp_path):
    ok, detail = bench._probe_redirected_final_complete_announces(tmp_path)
    assert ok, detail


def test_redirected_mid_complete_cascades(tmp_path):
    ok, detail = bench._probe_redirected_mid_complete_cascades(tmp_path)
    assert ok, detail


def test_transformed_output_falls_back_to_state(tmp_path):
    ok, detail = bench._probe_transformed_output_falls_back_to_state(tmp_path)
    assert ok, detail


def test_redirected_refusal_silent(tmp_path):
    ok, detail = bench._probe_redirected_refusal_silent(tmp_path)
    assert ok, detail


def test_missing_exit_status_stays_fail_open(tmp_path):
    ok, detail = bench._probe_missing_exit_status_stays_fail_open(tmp_path)
    assert ok, detail


def test_redirected_complete_cascades_all_runs(tmp_path):
    ok, detail = bench._probe_redirected_complete_cascades_all_runs(tmp_path)
    assert ok, detail
