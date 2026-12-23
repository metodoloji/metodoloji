"""E-492: workflow CLI refusals print quoted, anchored runnable remedies.

The bench `scripts/bench/bench_workflow_cli_refusal_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_cli_refusal_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_missing_spec_source_remedies_are_exact_and_anchored(tmp_path):
    ok, detail = bench._probe_missing_source(tmp_path)
    assert ok, detail


def test_malformed_flag_remedy_preserves_flags_and_executes(tmp_path):
    ok, detail = bench._probe_malformed_flag(tmp_path)
    assert ok, detail


def test_missing_slug_remedies_pick_and_list_execute(tmp_path):
    ok, detail = bench._probe_missing_slug(tmp_path)
    assert ok, detail


def test_adopt_refusals_carry_anchored_adopt_command(tmp_path):
    ok, detail = bench._probe_adopt_refusals(tmp_path)
    assert ok, detail


def test_copied_plugin_self_anchors_and_clean_output_stays_command_free(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots(tmp_path)
    assert ok, detail
