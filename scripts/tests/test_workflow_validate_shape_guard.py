"""E-595: refuse malformed stage shapes without crashing spec validation.

The bench `scripts/bench/bench_workflow_validate_shape_guard.py` is the measured
contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_validate_shape_guard as bench  # noqa: E402


def test_non_string_stage_ids_refused(tmp_path):
    ok, detail = bench._probe_non_string_stage_ids_refused(tmp_path)
    assert ok, detail


def test_non_list_next_refused(tmp_path):
    ok, detail = bench._probe_non_list_next_refused(tmp_path)
    assert ok, detail


def test_create_refuses_before_writing(tmp_path):
    ok, detail = bench._probe_create_refuses_before_writing(tmp_path)
    assert ok, detail


def test_direct_validate_and_reachability(tmp_path):
    ok, detail = bench._probe_direct_validate_and_reachability(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_advisory_and_command_free_refusal(tmp_path):
    ok, detail = bench._probe_advisory_and_command_free_refusal(tmp_path)
    assert ok, detail
