"""E-526: create-record usage refusals quote anchored commands.

The bench `scripts/bench/bench_create_record_usage_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_create_record_usage_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_unknown_flag_quotes_anchored_command(tmp_path):
    ok, detail = bench._probe_unknown_flag(tmp_path)
    assert ok, detail


def test_missing_and_dangling_values_quote_placeholders(tmp_path):
    ok, detail = bench._probe_missing_and_dangling(tmp_path)
    assert ok, detail


def test_invalid_choices_quote_anchored_commands(tmp_path):
    ok, detail = bench._probe_invalid_choices(tmp_path)
    assert ok, detail


def test_filled_printed_command_executes_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute_placeholders(tmp_path)
    assert ok, detail


def test_copied_plugin_and_existing_refusals(tmp_path):
    ok, detail = bench._probe_copied_plugin(tmp_path)
    assert ok, detail


def test_project_root_forms_quote_or_resolve(tmp_path):
    ok, detail = bench._probe_project_root_forms(tmp_path)
    assert ok, detail


def test_repeated_refusals_are_deterministic_per_root(tmp_path):
    ok, detail = bench._probe_determinism(tmp_path)
    assert ok, detail
