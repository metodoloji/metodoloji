"""E-534: a cascade that completes the last open run reaches the human channel.

The bench `scripts/bench/bench_workflow_kernel_completed_turn_notice.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_kernel_completed_turn_notice as bench  # noqa: E402


def test_completed_cascade_announced(tmp_path):
    ok, detail = bench._probe_completed_cascade_announced(tmp_path)
    assert ok, detail


def test_language_and_bound(tmp_path):
    ok, detail = bench._probe_language_and_bound(tmp_path)
    assert ok, detail


def test_active_partial_keeps_advisory(tmp_path):
    ok, detail = bench._probe_active_partial_keeps_advisory(tmp_path)
    assert ok, detail


def test_unrelated_and_noop_silent(tmp_path):
    ok, detail = bench._probe_unrelated_and_noop_silent(tmp_path)
    assert ok, detail


def test_long_chain_bounded(tmp_path):
    ok, detail = bench._probe_long_chain_bounded(tmp_path)
    assert ok, detail


def test_malformed_payload_fail_open(tmp_path):
    ok, detail = bench._probe_malformed_payload_fail_open(tmp_path)
    assert ok, detail
