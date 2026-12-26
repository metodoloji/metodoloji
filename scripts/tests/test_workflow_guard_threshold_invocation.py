"""E-537: guard workflow thresholds recognise global options and ignore prose.

The bench `scripts/bench/bench_workflow_guard_threshold_invocation.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_guard_threshold_invocation as bench  # noqa: E402


def test_global_root_force_asks(tmp_path):
    ok, detail = bench._probe_global_root_force_asks(tmp_path)
    assert ok, detail


def test_chained_and_block_ask(tmp_path):
    ok, detail = bench._probe_chained_and_block_ask(tmp_path)
    assert ok, detail


def test_global_root_create_asks(tmp_path):
    ok, detail = bench._probe_global_root_create_asks(tmp_path)
    assert ok, detail


def test_prose_mentions_allowed(tmp_path):
    ok, detail = bench._probe_prose_mentions_allowed(tmp_path)
    assert ok, detail


def test_plain_and_status_allowed(tmp_path):
    ok, detail = bench._probe_plain_and_status_allowed(tmp_path)
    assert ok, detail


def test_openhands_relay_and_standard_ask(tmp_path):
    ok, detail = bench._probe_openhands_relay_and_standard_ask(tmp_path)
    assert ok, detail
