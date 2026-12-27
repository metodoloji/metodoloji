"""E-556: history --limit must be a positive integer.

The bench `scripts/bench/bench_workflow_history_limit_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_history_limit_guard as bench  # noqa: E402


def test_invalid_limits_refused(tmp_path):
    ok, detail = bench._probe_invalid_limits_refused(tmp_path)
    assert ok, detail


def test_missing_slug_precedence(tmp_path):
    ok, detail = bench._probe_missing_slug_precedence(tmp_path)
    assert ok, detail


def test_positive_limits_last_n(tmp_path):
    ok, detail = bench._probe_positive_limits_last_n(tmp_path)
    assert ok, detail


def test_default_history_unchanged(tmp_path):
    ok, detail = bench._probe_default_history_unchanged(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_refusals_command_free(tmp_path):
    ok, detail = bench._probe_refusals_command_free(tmp_path)
    assert ok, detail
