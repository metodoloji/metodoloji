"""E-536: workflow CLI mutation detection handles global options and prose.

The bench `scripts/bench/bench_workflow_kernel_cli_mutation_detection.py` is
the measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_kernel_cli_mutation_detection as bench  # noqa: E402


def test_global_root_completion_announced(tmp_path):
    ok, detail = bench._probe_global_root_completion_announced(tmp_path)
    assert ok, detail


def test_global_root_partial_advisory(tmp_path):
    ok, detail = bench._probe_global_root_partial_advisory(tmp_path)
    assert ok, detail


def test_global_root_refusal_silent(tmp_path):
    ok, detail = bench._probe_global_root_refusal_silent(tmp_path)
    assert ok, detail


def test_prose_mention_silent(tmp_path):
    ok, detail = bench._probe_prose_mention_silent(tmp_path)
    assert ok, detail


def test_global_root_status_fast_exit(tmp_path):
    ok, detail = bench._probe_global_root_status_fast_exit(tmp_path)
    assert ok, detail


def test_standard_and_chained_invocations(tmp_path):
    ok, detail = bench._probe_standard_and_chained_invocations(tmp_path)
    assert ok, detail
