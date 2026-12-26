"""E-535: a manual CLI complete that finishes the last open run reaches the human.

The bench `scripts/bench/bench_workflow_kernel_cli_completed_turn_notice.py` is
the measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_kernel_cli_completed_turn_notice as bench  # noqa: E402


def test_cli_completion_announced(tmp_path):
    ok, detail = bench._probe_cli_completion_announced(tmp_path)
    assert ok, detail


def test_partial_completion_keeps_advisory(tmp_path):
    ok, detail = bench._probe_partial_completion_keeps_advisory(tmp_path)
    assert ok, detail


def test_refused_completion_silent(tmp_path):
    ok, detail = bench._probe_refused_completion_silent(tmp_path)
    assert ok, detail


def test_unrelated_and_malformed_silent(tmp_path):
    ok, detail = bench._probe_unrelated_and_malformed_silent(tmp_path)
    assert ok, detail


def test_language_and_bound(tmp_path):
    ok, detail = bench._probe_language_and_bound(tmp_path)
    assert ok, detail


def test_equals_stage_spelling(tmp_path):
    ok, detail = bench._probe_equals_stage_spelling(tmp_path)
    assert ok, detail
