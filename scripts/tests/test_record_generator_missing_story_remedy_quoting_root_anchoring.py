"""E-502: QR and S generator missing --story refusals quote anchored commands.

The bench `scripts/bench/bench_record_generator_missing_story_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_record_generator_missing_story_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_qr_missing_story_refusal_quotes_anchored_command_for_spaced_root(tmp_path):
    ok, detail = bench._probe_exact_qr_refusal(tmp_path)
    assert ok, detail


def test_s_missing_story_refusal_quotes_anchored_command_for_spaced_root(tmp_path):
    ok, detail = bench._probe_exact_s_refusal(tmp_path)
    assert ok, detail


def test_printed_missing_story_remedies_execute_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_printed(tmp_path)
    assert ok, detail


def test_empty_and_equals_story_syntax_and_qr_status_stay_clean(tmp_path):
    ok, detail = bench._probe_empty_and_equals_syntax(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_script_paths_and_stays_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
