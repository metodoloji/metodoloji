"""E-590: binary/non-UTF-8 authored workflow specs are refused as JSON, not tracebacks.

The bench `scripts/bench/bench_workflow_binary_spec_load_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_binary_spec_load_guard as bench  # noqa: E402


def test_validate_binary_spec(tmp_path):
    ok, detail = bench._probe_validate_binary_spec(tmp_path)
    assert ok, detail


def test_create_refuses_before_writing(tmp_path):
    ok, detail = bench._probe_create_refuses_before_writing(tmp_path)
    assert ok, detail


def test_spec_load_raises_spec_error(tmp_path):
    ok, detail = bench._probe_spec_load_raises_spec_error(tmp_path)
    assert ok, detail


def test_cli_diagnostics_distinct(tmp_path):
    ok, detail = bench._probe_cli_diagnostics_distinct(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_refusals_command_free(tmp_path):
    ok, detail = bench._probe_refusals_command_free(tmp_path)
    assert ok, detail
