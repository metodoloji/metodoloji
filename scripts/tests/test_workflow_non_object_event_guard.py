"""E-591: non-object JSON lines in events.jsonl are skipped instead of crashing read_events.

The bench `scripts/bench/bench_workflow_non_object_event_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_non_object_event_guard as bench  # noqa: E402


def test_read_events_skips_non_object_lines(tmp_path):
    ok, detail = bench._probe_read_events_skips_non_object_lines(tmp_path)
    assert ok, detail


def test_slug_filter_preserves_identity(tmp_path):
    ok, detail = bench._probe_slug_filter_preserves_identity(tmp_path)
    assert ok, detail


def test_corrupt_log_shapes(tmp_path):
    ok, detail = bench._probe_corrupt_log_shapes(tmp_path)
    assert ok, detail


def test_limit_binds_over_surviving_events(tmp_path):
    ok, detail = bench._probe_limit_binds_over_surviving_events(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_cli_survives_poisoned_events(tmp_path):
    ok, detail = bench._probe_cli_survives_poisoned_events(tmp_path)
    assert ok, detail
