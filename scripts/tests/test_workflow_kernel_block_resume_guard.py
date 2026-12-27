"""E-549: kernel-blocked resume guard.

The bench `scripts/bench/bench_workflow_kernel_block_resume_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_kernel_block_resume_guard as bench  # noqa: E402


def test_resume_refuses_kernel_block(tmp_path):
    ok, detail = bench._probe_resume_refuses_kernel_block(tmp_path)
    assert ok, detail


def test_user_block_still_resumes(tmp_path):
    ok, detail = bench._probe_user_block_still_resumes(tmp_path)
    assert ok, detail


def test_audit_refused_resume_silent(tmp_path):
    ok, detail = bench._probe_audit_refused_resume_silent(tmp_path)
    assert ok, detail


def test_advisory_and_notice_kernel_block(tmp_path):
    ok, detail = bench._probe_advisory_and_notice_kernel_block(tmp_path)
    assert ok, detail


def test_isolation_and_existing_refusals(tmp_path):
    ok, detail = bench._probe_isolation_and_existing_refusals(tmp_path)
    assert ok, detail


def test_refusals_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_refusals_deterministic_isolated(tmp_path)
    assert ok, detail
