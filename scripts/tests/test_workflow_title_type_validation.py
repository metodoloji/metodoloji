"""E-566: workflow spec and stage titles must be strings.

The bench `scripts/bench/bench_workflow_title_type_validation.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_title_type_validation as bench  # noqa: E402


def test_title_types_refused(tmp_path):
    ok, detail = bench._probe_title_types_refused(tmp_path)
    assert ok, detail


def test_create_refuses_before_writing(tmp_path):
    ok, detail = bench._probe_create_refuses_before_writing(tmp_path)
    assert ok, detail


def test_valid_title_runs(tmp_path):
    ok, detail = bench._probe_valid_title_runs(tmp_path)
    assert ok, detail


def test_diagnostics_keep_context(tmp_path):
    ok, detail = bench._probe_diagnostics_keep_context(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_refusals_command_free(tmp_path):
    ok, detail = bench._probe_refusals_command_free(tmp_path)
    assert ok, detail
