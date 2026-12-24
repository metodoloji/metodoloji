"""E-513: run_triggers usage refusals quote anchored commands.

The bench `scripts/bench/bench_run_triggers_usage_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_run_triggers_usage_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_no_arguments_quote_exact_anchored_placeholders(tmp_path):
    ok, detail = bench._probe_no_arguments(tmp_path)
    assert ok, detail


def test_missing_required_subsets_resolve_paths_and_fill_placeholders(tmp_path):
    ok, detail = bench._probe_missing_required(tmp_path)
    assert ok, detail


def test_invalid_int_and_float_values_quote_anchored_commands(tmp_path):
    ok, detail = bench._probe_invalid_int_and_float(tmp_path)
    assert ok, detail


def test_unknown_flag_drops_flag_and_preserves_options(tmp_path):
    ok, detail = bench._probe_unknown_flag(tmp_path)
    assert ok, detail


def test_dangling_and_equals_values_quote_fillable_placeholders(tmp_path):
    ok, detail = bench._probe_dangling_and_equals(tmp_path)
    assert ok, detail


def test_filled_no_argument_command_executes_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute_placeholder(tmp_path)
    assert ok, detail


def test_copied_plugin_existing_refusal_and_two_root_determinism(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_determinism(tmp_path)
    assert ok, detail
