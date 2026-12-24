"""E-507: bump-version usage/value refusals quote anchored commands.

The bench `scripts/bench/bench_bump_version_usage_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_bump_version_usage_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_by_zero_refusal_quotes_exact_anchored_by_command(tmp_path):
    ok, detail = bench._probe_by_zero(tmp_path)
    assert ok, detail


def test_conflicting_pair_refusal_prints_two_anchored_commands(tmp_path):
    ok, detail = bench._probe_conflicting_pair(tmp_path)
    assert ok, detail


def test_all_three_target_flags_print_three_anchored_commands(tmp_path):
    ok, detail = bench._probe_all_three_flags(tmp_path)
    assert ok, detail


def test_backwards_refusal_quotes_anchored_set_version_command(tmp_path):
    ok, detail = bench._probe_backwards(tmp_path)
    assert ok, detail


def test_malformed_target_value_refusals_quote_anchored_commands(tmp_path):
    ok, detail = bench._probe_value_refusals(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_own_script_and_benign_commands_stay_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
