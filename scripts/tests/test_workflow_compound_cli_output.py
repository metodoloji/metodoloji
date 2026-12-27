"""E-541: compound workflow CLI output carries several JSON results.

The bench `scripts/bench/bench_workflow_compound_cli_output.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_compound_cli_output as bench  # noqa: E402


def test_status_then_complete_cascades(tmp_path):
    ok, detail = bench._probe_status_then_complete_cascades(tmp_path)
    assert ok, detail


def test_complete_then_status_announces(tmp_path):
    ok, detail = bench._probe_complete_then_status_announces(tmp_path)
    assert ok, detail


def test_three_invocations_use_last_stage(tmp_path):
    ok, detail = bench._probe_three_invocations_use_last_stage(tmp_path)
    assert ok, detail


def test_refused_mutation_trailing_status_silent(tmp_path):
    ok, detail = bench._probe_refused_mutation_trailing_status_silent(tmp_path)
    assert ok, detail


def test_complete_then_status_error_announces(tmp_path):
    ok, detail = bench._probe_complete_then_status_error_announces(tmp_path)
    assert ok, detail


def test_noisy_multi_object_and_garbage(tmp_path):
    ok, detail = bench._probe_noisy_multi_object_and_garbage(tmp_path)
    assert ok, detail
