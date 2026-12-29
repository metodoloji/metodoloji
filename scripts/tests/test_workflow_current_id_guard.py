"""E-609: a state whose `current` stage id is non-bare or `end` is corrupt, never a wedge.

The bench `scripts/bench/bench_workflow_current_id_guard.py` is the measured
contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_current_id_guard as bench  # noqa: E402


def test_list_marks_non_bare_current_corrupt(tmp_path):
    ok, detail = bench._probe_list_marks_non_bare_current_corrupt(tmp_path)
    assert ok, detail


def test_commands_refuse_naming_corrupt_file(tmp_path):
    ok, detail = bench._probe_commands_refuse_naming_corrupt_file(tmp_path)
    assert ok, detail


def test_create_refuses_even_with_force(tmp_path):
    ok, detail = bench._probe_create_refuses_even_with_force(tmp_path)
    assert ok, detail


def test_write_state_guard_and_valid_current(tmp_path):
    ok, detail = bench._probe_write_state_guard_and_valid_current(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_command_free_advisory_and_healthy_sibling(tmp_path):
    ok, detail = bench._probe_command_free_advisory_and_healthy_sibling(tmp_path)
    assert ok, detail
