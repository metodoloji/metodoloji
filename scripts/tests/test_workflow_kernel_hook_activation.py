"""E-531: workflow kernel deterministic activation through PostToolUse hooks.

The bench `scripts/bench/bench_workflow_kernel_hook_activation.py` is the
measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_kernel_hook_activation as bench  # noqa: E402


def test_claude_artifact_write_advances_and_announces(tmp_path):
    ok, detail = bench._probe_claude_write_artifact(tmp_path)
    assert ok, detail


def test_terminal_artifact_writes_advance(tmp_path):
    ok, detail = bench._probe_terminal_artifact_writes(tmp_path)
    assert ok, detail


def test_opencode_patch_multipath_glob_and_replacement_advance(tmp_path):
    ok, detail = bench._probe_opencode_patch_multipath_glob(tmp_path)
    assert ok, detail


def test_unrelated_and_unsatisfied_writes_stay_quiet_until_satisfied(tmp_path):
    ok, detail = bench._probe_unrelated_and_unsatisfied_writes(tmp_path)
    assert ok, detail


def test_inactive_completed_command_and_off_mode_runs_do_not_advance(tmp_path):
    ok, detail = bench._probe_inactive_and_off_modes(tmp_path)
    assert ok, detail


def test_adopt_mutation_is_audited_and_announced_while_read_verbs_stay_silent(tmp_path):
    ok, detail = bench._probe_adopt_mutation_vs_read_only(tmp_path)
    assert ok, detail


def test_record_auto_adopt_and_two_root_determinism(tmp_path):
    ok, detail = bench._probe_record_write_and_determinism(tmp_path)
    assert ok, detail


def test_plugin_invariants_and_fail_open(tmp_path):
    ok, detail = bench._probe_plugin_invariants_and_fail_open(tmp_path)
    assert ok, detail
