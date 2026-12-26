"""E-530: orient and skeleton argparse usage refusals quote anchored commands.

The bench `scripts/bench/bench_orient_skeleton_usage_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_orient_skeleton_usage_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_unknown_flag_refusal_quotes_anchored_command_and_drops_unknown(tmp_path):
    ok, detail = bench._probe_unknown_flag(tmp_path)
    assert ok, detail


def test_dangling_project_root_values_quote_anchored_commands_with_placeholder(tmp_path):
    ok, detail = bench._probe_dangling_values(tmp_path)
    assert ok, detail


def test_equals_relative_project_root_resolves_in_anchored_commands(tmp_path):
    ok, detail = bench._probe_equals_relative_root(tmp_path)
    assert ok, detail


def test_skeleton_conflicting_actions_keep_first_and_quote_anchored_command(tmp_path):
    ok, detail = bench._probe_skeleton_conflict(tmp_path)
    assert ok, detail


def test_printed_usage_remedies_execute_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_printed(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_script_paths_and_stays_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_determinism(tmp_path)
    assert ok, detail
