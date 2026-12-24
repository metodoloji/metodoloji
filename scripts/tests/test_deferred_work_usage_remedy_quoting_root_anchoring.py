"""E-510: deferred-work usage refusals quote anchored commands.

The bench `scripts/bench/bench_deferred_work_usage_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_deferred_work_usage_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_no_action_quotes_anchored_check_with_root_placeholder(tmp_path):
    ok, detail = bench._probe_no_action(tmp_path)
    assert ok, detail


def test_conflicting_actions_keep_first_action_and_quote(tmp_path):
    ok, detail = bench._probe_conflicting_actions(tmp_path)
    assert ok, detail


def test_invalid_severity_and_unknown_flag_quote_anchored_commands(tmp_path):
    ok, detail = bench._probe_invalid_severity_and_unknown(tmp_path)
    assert ok, detail


def test_dangling_and_equals_values_quote_fillable_placeholders(tmp_path):
    ok, detail = bench._probe_dangling_and_equals(tmp_path)
    assert ok, detail


def test_filled_commands_execute_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute_printed(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_own_script_and_benign_check_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
