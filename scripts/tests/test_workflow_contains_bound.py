"""E-578: contains-token bound validation.

The bench `scripts/bench/bench_workflow_contains_bound.py` is the measured
contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_contains_bound as bench  # noqa: E402


def test_validate_token_bound(tmp_path):
    ok, detail = bench._probe_validate_token_bound(tmp_path)
    assert ok, detail


def test_create_refuses_before_writing(tmp_path):
    ok, detail = bench._probe_create_refuses_before_writing(tmp_path)
    assert ok, detail


def test_audit_refused_token_list_silent(tmp_path):
    ok, detail = bench._probe_audit_refused_token_list_silent(tmp_path)
    assert ok, detail


def test_complete_enforces_bound_tokens(tmp_path):
    ok, detail = bench._probe_complete_enforces_bound_tokens(tmp_path)
    assert ok, detail


def test_existing_contains_checks_intact(tmp_path):
    ok, detail = bench._probe_existing_contains_checks_intact(tmp_path)
    assert ok, detail


def test_refusals_rooted_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_refusals_rooted_deterministic_isolated(tmp_path)
    assert ok, detail
