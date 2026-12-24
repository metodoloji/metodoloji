"""E-506: deferred-work unknown-id close refusal quotes an anchored remedy.

The bench `scripts/bench/bench_deferred_work_unknown_close_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_deferred_work_unknown_close_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_unknown_id_refusal_prints_exact_quoted_anchored_close_command(tmp_path):
    ok, detail = bench._probe_exact(tmp_path)
    assert ok, detail


def test_printed_placeholder_command_closes_existing_entry_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute(tmp_path)
    assert ok, detail


def test_missing_resolution_and_equals_syntax_refusals_carry_placeholders(tmp_path):
    ok, detail = bench._probe_missing_resolution_and_equals(tmp_path)
    assert ok, detail


def test_bare_numeric_id_and_spaced_resolution_quote_and_execute(tmp_path):
    ok, detail = bench._probe_bare_numeric_and_spaced_resolution(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_own_script_and_live_source_drops_legacy_line(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_benign_operations_stay_command_free(tmp_path):
    ok, detail = bench._probe_benign_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
