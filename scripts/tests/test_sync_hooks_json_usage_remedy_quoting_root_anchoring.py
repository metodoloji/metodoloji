"""E-528: sync-hooks-json usage refusals quote anchored commands.

The bench `scripts/bench/bench_sync_hooks_json_usage_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_sync_hooks_json_usage_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_missing_action_quotes_anchored_check_command(tmp_path):
    ok, detail = bench._probe_missing_action(tmp_path)
    assert ok, detail


def test_conflicting_actions_preserve_first_action(tmp_path):
    ok, detail = bench._probe_conflicting_actions(tmp_path)
    assert ok, detail


def test_equals_and_extra_args_quote_anchored_commands(tmp_path):
    ok, detail = bench._probe_equals_and_extra_args(tmp_path)
    assert ok, detail


def test_printed_remedies_repair_and_check_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute_remedies(tmp_path)
    assert ok, detail


def test_copied_plugin_and_benign_output(tmp_path):
    ok, detail = bench._probe_copied_plugin(tmp_path)
    assert ok, detail


def test_relative_manifest_resolves_against_caller_cwd(tmp_path):
    ok, detail = bench._probe_relative_manifest(tmp_path)
    assert ok, detail


def test_repeated_refusals_are_deterministic_per_manifest(tmp_path):
    ok, detail = bench._probe_determinism(tmp_path)
    assert ok, detail
