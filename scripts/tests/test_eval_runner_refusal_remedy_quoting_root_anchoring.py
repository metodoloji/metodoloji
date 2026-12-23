"""E-491: run_evals CLI refusal remedies quote anchored script and paths.

The bench `scripts/bench/bench_eval_runner_refusal_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_eval_runner_refusal_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_exact_quoted_anchored_refusals_preserve_variant_placeholder(tmp_path):
    ok, detail = bench._probe_exact_refusal(tmp_path)
    assert ok, detail


def test_printed_remedies_execute_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_refusal(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_run_evals_script_path(tmp_path):
    ok, detail = bench._probe_copied_plugin(tmp_path)
    assert ok, detail


def test_clean_output_stays_command_free_and_source_drops_legacy(tmp_path):
    ok, detail = bench._probe_benign_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
