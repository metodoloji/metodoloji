"""E-495: workflow-builder scanner refusals quote anchored runnable commands.

The bench `scripts/bench/bench_workflow_builder_scanner_refusal_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_builder_scanner_refusal_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_exact_quoted_anchored_refusals_for_spaced_roots(tmp_path):
    ok, detail = bench._probe_exact(tmp_path)
    assert ok, detail


def test_printed_refusal_commands_execute_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_scanner_script_paths(tmp_path):
    ok, detail = bench._probe_copied_plugin(tmp_path)
    assert ok, detail


def test_valid_invocations_stay_command_free_and_source_keeps_helper(tmp_path):
    ok, detail = bench._probe_benign_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
