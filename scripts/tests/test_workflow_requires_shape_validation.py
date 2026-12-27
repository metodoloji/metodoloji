"""E-554: `requires` shape and self-requirement validation.

The bench `scripts/bench/bench_workflow_requires_shape_validation.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_requires_shape_validation as bench  # noqa: E402


def test_non_list_requires(tmp_path):
    ok, detail = bench._probe_non_list_requires(tmp_path)
    assert ok, detail


def test_entry_shapes(tmp_path):
    ok, detail = bench._probe_entry_shapes(tmp_path)
    assert ok, detail


def test_self_and_unknown_requires(tmp_path):
    ok, detail = bench._probe_self_and_unknown_requires(tmp_path)
    assert ok, detail


def test_create_refuses_and_complete_enforces(tmp_path):
    ok, detail = bench._probe_create_refuses_and_complete_enforces(tmp_path)
    assert ok, detail


def test_builtins_and_valid_spec_run(tmp_path):
    ok, detail = bench._probe_builtins_and_valid_spec_run(tmp_path)
    assert ok, detail


def test_refusals_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_refusals_deterministic_isolated(tmp_path)
    assert ok, detail
