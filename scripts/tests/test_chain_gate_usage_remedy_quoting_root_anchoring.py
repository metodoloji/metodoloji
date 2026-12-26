"""E-527: chain-gate usage refusals quote anchored commands.

The bench `scripts/bench/bench_chain_gate_usage_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_chain_gate_usage_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_missing_stage_quotes_anchored_placeholders(tmp_path):
    ok, detail = bench._probe_missing_stage(tmp_path)
    assert ok, detail


def test_unknown_flag_preserves_flags_and_resolves_root(tmp_path):
    ok, detail = bench._probe_unknown_flag(tmp_path)
    assert ok, detail


def test_invalid_choices_quote_anchored_commands(tmp_path):
    ok, detail = bench._probe_invalid_choices(tmp_path)
    assert ok, detail


def test_dangling_values_quote_placeholders(tmp_path):
    ok, detail = bench._probe_dangling_values(tmp_path)
    assert ok, detail


def test_filled_printed_command_executes_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute_placeholders(tmp_path)
    assert ok, detail


def test_copied_plugin_and_benign_output(tmp_path):
    ok, detail = bench._probe_copied_plugin(tmp_path)
    assert ok, detail


def test_repeated_refusals_are_deterministic_per_root(tmp_path):
    ok, detail = bench._probe_determinism(tmp_path)
    assert ok, detail
