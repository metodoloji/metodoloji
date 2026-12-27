"""E-548: branch-flag declaration validation.

The bench `scripts/bench/bench_workflow_branch_flag_declaration.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_branch_flag_declaration as bench  # noqa: E402


def test_flag_undeclared_refused_preserves_state(tmp_path):
    ok, detail = bench._probe_flag_undeclared_refused_preserves_state(tmp_path)
    assert ok, detail


def test_create_undeclared_flag_before_writing(tmp_path):
    ok, detail = bench._probe_create_undeclared_flag_before_writing(tmp_path)
    assert ok, detail


def test_audit_refused_flag_silent(tmp_path):
    ok, detail = bench._probe_audit_refused_flag_silent(tmp_path)
    assert ok, detail


def test_declared_flag_steers_and_clears(tmp_path):
    ok, detail = bench._probe_declared_flag_steers_and_clears(tmp_path)
    assert ok, detail


def test_no_branch_flags_spec_and_broken_runs(tmp_path):
    ok, detail = bench._probe_no_branch_flags_spec_and_broken_runs(tmp_path)
    assert ok, detail


def test_refusals_rooted_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_refusals_rooted_deterministic_isolated(tmp_path)
    assert ok, detail
