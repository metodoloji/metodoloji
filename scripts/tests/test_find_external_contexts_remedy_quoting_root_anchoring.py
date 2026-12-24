"""E-503: the external-context finder's usage refusals quote anchored commands.

The bench `scripts/bench/bench_find_external_contexts_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_find_external_contexts_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_blank_query_refusal_quotes_anchored_command_for_spaced_root(tmp_path):
    ok, detail = bench._probe_blank_query(tmp_path)
    assert ok, detail


def test_invalid_bounds_refusals_quote_anchored_commands(tmp_path):
    ok, detail = bench._probe_invalid_bounds(tmp_path)
    assert ok, detail


def test_missing_required_flags_quote_fillable_anchored_commands(tmp_path):
    ok, detail = bench._probe_missing_required(tmp_path)
    assert ok, detail


def test_invalid_today_refusals_quote_anchored_commands(tmp_path):
    ok, detail = bench._probe_invalid_today(tmp_path)
    assert ok, detail


def test_printed_remedies_execute_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_printed(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_script_path_and_stays_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
