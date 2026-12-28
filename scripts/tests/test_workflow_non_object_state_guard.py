"""E-585: non-object workflow state is corrupt.

The bench `scripts/bench/bench_workflow_non_object_state_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_non_object_state_guard as bench  # noqa: E402


def test_list_marks_non_object_corrupt(tmp_path):
    ok, detail = bench._probe_list_marks_non_object_corrupt(tmp_path)
    assert ok, detail


def test_commands_refuse_naming_corrupt_file(tmp_path):
    ok, detail = bench._probe_commands_refuse_naming_corrupt_file(tmp_path)
    assert ok, detail


def test_create_refuses_even_with_force(tmp_path):
    ok, detail = bench._probe_create_refuses_even_with_force(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_write_state_guard_and_valid_object(tmp_path):
    ok, detail = bench._probe_write_state_guard_and_valid_object(tmp_path)
    assert ok, detail


def test_command_free_and_advisory_fail_open(tmp_path):
    ok, detail = bench._probe_command_free_and_advisory_fail_open(tmp_path)
    assert ok, detail
