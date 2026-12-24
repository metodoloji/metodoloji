"""E-505: create-record duplicate-field refusals quote anchored commands.

The bench `scripts/bench/bench_create_record_duplicate_field_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_create_record_duplicate_field_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_repeated_field_date_refusal_quotes_anchored_command(tmp_path):
    ok, detail = bench._probe_repeated_field_date(tmp_path)
    assert ok, detail


def test_convenience_flag_conflict_quotes_anchored_command(tmp_path):
    ok, detail = bench._probe_convenience_flag_conflict(tmp_path)
    assert ok, detail


def test_equals_syntax_and_ir_duplicate_field_refusals_quote_anchored_commands(tmp_path):
    ok, detail = bench._probe_equals_syntax_and_ir_kind(tmp_path)
    assert ok, detail


def test_multiple_conflicts_quote_anchored_commands_dropping_every_duplicate(tmp_path):
    ok, detail = bench._probe_multiple_conflicts(tmp_path)
    assert ok, detail


def test_spaced_arguments_are_quoted_and_execute_verbatim(tmp_path):
    ok, detail = bench._probe_spaced_arguments(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_script_path_and_stays_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
