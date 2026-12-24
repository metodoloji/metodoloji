"""E-509: prepass_cases usage refusals quote anchored commands.

The bench `scripts/bench/bench_prepass_cases_usage_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_prepass_cases_usage_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_no_arguments_quote_exact_anchored_command(tmp_path):
    ok, detail = bench._probe_no_arguments(tmp_path)
    assert ok, detail


def test_missing_required_flags_preserve_supplied_paths(tmp_path):
    ok, detail = bench._probe_missing_one(tmp_path)
    assert ok, detail


def test_unknown_flag_keeps_supplied_options_and_drops_flag(tmp_path):
    ok, detail = bench._probe_unknown_flag(tmp_path)
    assert ok, detail


def test_dangling_and_equals_syntax_quote_fillable_commands(tmp_path):
    ok, detail = bench._probe_dangling_and_equals(tmp_path)
    assert ok, detail


def test_filled_command_executes_and_malformed_cases_stay_command_free(tmp_path):
    ok, detail = bench._probe_execute_and_malformed(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_own_script_and_benign_success_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
