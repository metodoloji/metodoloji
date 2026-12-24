"""E-511: sync-story-qr usage refusals quote anchored commands.

The bench `scripts/bench/bench_sync_story_qr_usage_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_sync_story_qr_usage_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_unknown_flag_without_root_quotes_anchored_placeholder(tmp_path):
    ok, detail = bench._probe_unknown_no_root(tmp_path)
    assert ok, detail


def test_dangling_and_empty_root_quote_anchored_placeholder(tmp_path):
    ok, detail = bench._probe_dangling_root(tmp_path)
    assert ok, detail


def test_extra_flag_with_root_keeps_flags_deduped_and_resolves_root(tmp_path):
    ok, detail = bench._probe_unknown_with_root(tmp_path)
    assert ok, detail


def test_filled_placeholder_command_executes_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute_placeholder(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_own_script_and_benign_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail


def test_apostrophe_equals_root_roundtrips_and_executes(tmp_path):
    ok, detail = bench._probe_apostrophe_equals_execution(tmp_path)
    assert ok, detail
