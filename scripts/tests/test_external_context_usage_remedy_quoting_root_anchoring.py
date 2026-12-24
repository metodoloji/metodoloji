"""E-508: external-context usage refusals quote anchored commands.

The bench `scripts/bench/bench_external_context_usage_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_external_context_usage_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_missing_and_unknown_subcommand_quote_anchored_check(tmp_path):
    ok, detail = bench._probe_missing_command(tmp_path)
    assert ok, detail


def test_missing_required_values_quote_exact_anchored_commands(tmp_path):
    ok, detail = bench._probe_missing_required(tmp_path)
    assert ok, detail


def test_blank_source_and_slug_quote_exact_anchored_commands(tmp_path):
    ok, detail = bench._probe_blank_required(tmp_path)
    assert ok, detail


def test_invalid_today_refusals_quote_anchored_command_and_execute(tmp_path):
    ok, detail = bench._probe_invalid_today(tmp_path)
    assert ok, detail


def test_filled_placeholder_commands_execute_from_another_cwd(tmp_path):
    ok, detail = bench._probe_placeholder_execution(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_own_script_and_benign_list_stays_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
