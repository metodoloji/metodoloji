"""E-501: Jev usage refusals quote anchored runnable commands.

The bench `scripts/bench/bench_jev_refusal_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_jev_refusal_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_empty_claim_refusal_quotes_anchored_command_for_spaced_root(tmp_path):
    ok, detail = bench._probe_exact_empty_claim(tmp_path)
    assert ok, detail


def test_invalid_source_type_refusal_quotes_anchored_command_for_spaced_root(tmp_path):
    ok, detail = bench._probe_exact_invalid_source_type(tmp_path)
    assert ok, detail


def test_printed_claim_and_source_type_remedies_execute_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute_printed(tmp_path)
    assert ok, detail


def test_all_six_stdout_conflicts_quote_anchored_commands(tmp_path):
    ok, detail = bench._probe_all_conflict_commands(tmp_path)
    assert ok, detail


def test_printed_conflict_remedy_executes_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute_conflict_remedy(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_script_path_and_stays_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
