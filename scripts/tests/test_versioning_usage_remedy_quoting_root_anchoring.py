"""E-504: the versioning CLI's usage refusals quote anchored commands.

The bench `scripts/bench/bench_versioning_usage_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_versioning_usage_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_no_mode_refusal_quotes_anchored_command_with_placeholder(tmp_path):
    ok, detail = bench._probe_no_mode(tmp_path)
    assert ok, detail


def test_invalid_position_refusals_quote_anchored_command(tmp_path):
    ok, detail = bench._probe_invalid_position(tmp_path)
    assert ok, detail


def test_invalid_version_value_refusals_quote_anchored_command(tmp_path):
    ok, detail = bench._probe_invalid_version_values(tmp_path)
    assert ok, detail


def test_empty_and_equals_value_syntax_quotes_anchored_command(tmp_path):
    ok, detail = bench._probe_empty_and_equals_syntax(tmp_path)
    assert ok, detail


def test_printed_remedies_execute_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_printed(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_script_path_and_stays_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_plugins_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_and_isolated_plugins(tmp_path)
    assert ok, detail
