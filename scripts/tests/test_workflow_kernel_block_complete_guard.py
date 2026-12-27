"""E-550: kernel-blocked complete refusal.

The bench `scripts/bench/bench_workflow_kernel_block_complete_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_kernel_block_complete_guard as bench  # noqa: E402


def test_complete_refuses_kernel_block(tmp_path):
    ok, detail = bench._probe_complete_refuses_kernel_block(tmp_path)
    assert ok, detail


def test_recovery_after_flag_and_resume(tmp_path):
    ok, detail = bench._probe_recovery_after_flag_and_resume(tmp_path)
    assert ok, detail


def test_user_block_runnable_resume(tmp_path):
    ok, detail = bench._probe_user_block_runnable_resume(tmp_path)
    assert ok, detail


def test_audit_refused_complete_silent(tmp_path):
    ok, detail = bench._probe_audit_refused_complete_silent(tmp_path)
    assert ok, detail


def test_sibling_isolation(tmp_path):
    ok, detail = bench._probe_sibling_isolation(tmp_path)
    assert ok, detail


def test_existing_refusals_and_isolation(tmp_path):
    ok, detail = bench._probe_existing_refusals_and_isolation(tmp_path)
    assert ok, detail
