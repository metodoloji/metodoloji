"""E-532: notebook writes activate the workflow kernel through hooks.

The bench `scripts/bench/bench_workflow_kernel_notebook_hook_activation.py`
is the measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_kernel_notebook_hook_activation as bench  # noqa: E402


def test_claude_notebook_activation(tmp_path):
    ok, detail = bench._probe_claude_notebook_activation(tmp_path)
    assert ok, detail


def test_runtime_notebooks_relative_cwd_and_delete(tmp_path):
    ok, detail = bench._probe_runtime_notebooks_relative_cwd_and_delete(tmp_path)
    assert ok, detail


def test_unrelated_unsatisfied_and_readonly(tmp_path):
    ok, detail = bench._probe_unrelated_unsatisfied_and_readonly(tmp_path)
    assert ok, detail


def test_guard_matcher_and_sync_validator(tmp_path):
    ok, detail = bench._probe_guard_matcher_and_sync_validator(tmp_path)
    assert ok, detail


def test_redaction_and_source_invariants(tmp_path):
    ok, detail = bench._probe_redaction_and_source_invariants(tmp_path)
    assert ok, detail


def test_determinism_and_fail_open(tmp_path):
    ok, detail = bench._probe_determinism_and_fail_open(tmp_path)
    assert ok, detail
