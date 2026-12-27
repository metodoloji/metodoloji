"""E-539: compound shell commands with multiple workflow.py invocations.

The bench `scripts/bench/bench_workflow_compound_cli_invocations.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_compound_cli_invocations as bench  # noqa: E402


def test_compound_status_then_complete_cascades(tmp_path):
    ok, detail = bench._probe_compound_status_then_complete_cascades(tmp_path)
    assert ok, detail


def test_compound_status_then_block_logged(tmp_path):
    ok, detail = bench._probe_compound_status_then_block_logged(tmp_path)
    assert ok, detail


def test_compound_forced_complete_asks(tmp_path):
    ok, detail = bench._probe_compound_forced_complete_asks(tmp_path)
    assert ok, detail


def test_compound_create_asks(tmp_path):
    ok, detail = bench._probe_compound_create_asks(tmp_path)
    assert ok, detail


def test_force_scope_and_python_option(tmp_path):
    ok, detail = bench._probe_force_scope_and_python_option(tmp_path)
    assert ok, detail


def test_readonly_compound_and_prose_silent(tmp_path):
    ok, detail = bench._probe_readonly_compound_and_prose_silent(tmp_path)
    assert ok, detail
