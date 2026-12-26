"""E-538: successful workflow CLI mutations feed the reconciler cascade.

The bench `scripts/bench/bench_workflow_kernel_cli_reconcile_cascade.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_kernel_cli_reconcile_cascade as bench  # noqa: E402


def test_full_artifact_cascades(tmp_path):
    ok, detail = bench._probe_full_artifact_cascades(tmp_path)
    assert ok, detail


def test_partial_artifact_stops(tmp_path):
    ok, detail = bench._probe_partial_artifact_stops(tmp_path)
    assert ok, detail


def test_refused_cli_does_not_reconcile(tmp_path):
    ok, detail = bench._probe_refused_cli_does_not_reconcile(tmp_path)
    assert ok, detail


def test_malformed_output_no_reconcile(tmp_path):
    ok, detail = bench._probe_malformed_output_no_reconcile(tmp_path)
    assert ok, detail


def test_block_then_resume_cascade(tmp_path):
    ok, detail = bench._probe_block_then_resume_cascade(tmp_path)
    assert ok, detail


def test_global_option_cascade(tmp_path):
    ok, detail = bench._probe_global_option_cascade(tmp_path)
    assert ok, detail
