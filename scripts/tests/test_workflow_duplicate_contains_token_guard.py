"""E-583: duplicate contains token guard.

The bench `scripts/bench/bench_workflow_duplicate_contains_token_guard.py` is
the measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_duplicate_contains_token_guard as bench  # noqa: E402


def test_validate_duplicate_tokens(tmp_path):
    ok, detail = bench._probe_validate_duplicate_tokens(tmp_path)
    assert ok, detail


def test_create_refuses_before_writing(tmp_path):
    ok, detail = bench._probe_create_refuses_before_writing(tmp_path)
    assert ok, detail


def test_complete_enforces_distinct_tokens_and_audit_silent(tmp_path):
    ok, detail = bench._probe_complete_enforces_distinct_tokens_and_audit_silent(tmp_path)
    assert ok, detail


def test_diagnostics_keep_context(tmp_path):
    ok, detail = bench._probe_diagnostics_keep_context(tmp_path)
    assert ok, detail


def test_refusals_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_refusals_deterministic_isolated(tmp_path)
    assert ok, detail


def test_refusals_command_free(tmp_path):
    ok, detail = bench._probe_refusals_command_free(tmp_path)
    assert ok, detail
