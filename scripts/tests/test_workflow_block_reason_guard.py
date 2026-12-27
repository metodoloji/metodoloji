"""E-558: a blank workflow block reason is refused without mutation.

The bench `scripts/bench/bench_workflow_block_reason_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_block_reason_guard as bench  # noqa: E402


def test_blank_reasons_refused(tmp_path):
    ok, detail = bench._probe_blank_reasons_refused(tmp_path)
    assert ok, detail


def test_valid_block_trimmed_and_resumed(tmp_path):
    ok, detail = bench._probe_valid_block_trimmed_and_resumed(tmp_path)
    assert ok, detail


def test_precedence(tmp_path):
    ok, detail = bench._probe_precedence(tmp_path)
    assert ok, detail


def test_blocked_run_reason_replace_and_blank_refusal(tmp_path):
    ok, detail = bench._probe_blocked_run_reason_replace_and_blank_refusal(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_refusals_command_free(tmp_path):
    ok, detail = bench._probe_refusals_command_free(tmp_path)
    assert ok, detail
