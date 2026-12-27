"""E-560: workflow stages require a real boolean `terminal` flag.

The bench `scripts/bench/bench_workflow_terminal_boolean_validation.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_terminal_boolean_validation as bench  # noqa: E402


def test_non_boolean_terminals_refused(tmp_path):
    ok, detail = bench._probe_non_boolean_terminals_refused(tmp_path)
    assert ok, detail


def test_create_refuses_before_writing(tmp_path):
    ok, detail = bench._probe_create_refuses_before_writing(tmp_path)
    assert ok, detail


def test_diagnostics_stage_scoped(tmp_path):
    ok, detail = bench._probe_diagnostics_stage_scoped(tmp_path)
    assert ok, detail


def test_valid_terminals_drive(tmp_path):
    ok, detail = bench._probe_valid_terminals_drive(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_refusals_command_free(tmp_path):
    ok, detail = bench._probe_refusals_command_free(tmp_path)
    assert ok, detail
