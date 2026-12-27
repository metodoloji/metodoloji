"""E-555: strict `when` condition shape validation.

The bench `scripts/bench/bench_workflow_when_shape_validation.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_when_shape_validation as bench  # noqa: E402


def test_non_string_equals(tmp_path):
    ok, detail = bench._probe_non_string_equals(tmp_path)
    assert ok, detail


def test_mixed_forms(tmp_path):
    ok, detail = bench._probe_mixed_forms(tmp_path)
    assert ok, detail


def test_container_shapes_and_composed(tmp_path):
    ok, detail = bench._probe_container_shapes_and_composed(tmp_path)
    assert ok, detail


def test_create_refuses_and_fixed_runs(tmp_path):
    ok, detail = bench._probe_create_refuses_and_fixed_runs(tmp_path)
    assert ok, detail


def test_builtins_and_branch_flag_consumed(tmp_path):
    ok, detail = bench._probe_builtins_and_branch_flag_consumed(tmp_path)
    assert ok, detail


def test_refusals_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_refusals_deterministic_isolated(tmp_path)
    assert ok, detail
