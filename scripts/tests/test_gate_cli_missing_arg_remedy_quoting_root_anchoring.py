"""E-498: run_experiment.py missing-argument refusals quote anchored commands.

The bench `scripts/bench/bench_gate_cli_missing_arg_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_gate_cli_missing_arg_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_exact_verify_refusal_command_for_spaced_root(tmp_path):
    ok, detail = bench._probe_exact_verify(tmp_path)
    assert ok, detail


def test_exact_reproduce_refusal_command_for_spaced_root(tmp_path):
    ok, detail = bench._probe_exact_reproduce(tmp_path)
    assert ok, detail


def test_exact_gate_missing_record_command_anchors_cwd(tmp_path):
    ok, detail = bench._probe_exact_gate_record(tmp_path)
    assert ok, detail


def test_exact_gate_missing_run_command_anchors_record_and_root(tmp_path):
    ok, detail = bench._probe_exact_gate_run(tmp_path)
    assert ok, detail


def test_printed_commands_execute_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_printed(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_script_path_and_stays_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
