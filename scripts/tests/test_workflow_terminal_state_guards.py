"""E-547: terminal workflow state guards for block and resume.

The bench `scripts/bench/bench_workflow_terminal_state_guards.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_terminal_state_guards as bench  # noqa: E402


def test_block_completed_refused_preserves_state(tmp_path):
    ok, detail = bench._probe_block_completed_refused_preserves_state(tmp_path)
    assert ok, detail


def test_terminal_marker_block_audit_silent(tmp_path):
    ok, detail = bench._probe_terminal_marker_block_audit_silent(tmp_path)
    assert ok, detail


def test_blocked_resume_preserved(tmp_path):
    ok, detail = bench._probe_blocked_resume_preserved(tmp_path)
    assert ok, detail


def test_resume_active_refused_preserves_state(tmp_path):
    ok, detail = bench._probe_resume_active_refused_preserves_state(tmp_path)
    assert ok, detail


def test_terminal_guards_isolated_per_run(tmp_path):
    ok, detail = bench._probe_terminal_guards_isolated_per_run(tmp_path)
    assert ok, detail


def test_refusals_rooted_deterministic_clean(tmp_path):
    ok, detail = bench._probe_refusals_rooted_deterministic_clean(tmp_path)
    assert ok, detail
