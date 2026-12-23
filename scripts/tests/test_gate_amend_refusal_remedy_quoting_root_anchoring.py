"""E-488: --amend-plan refusals quote anchored runnable refill commands.

The bench `scripts/bench/bench_gate_amend_refusal_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_gate_amend_refusal_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_missing_files_refusal_quotes_anchored_remedy(tmp_path):
    ok, detail = bench._probe_exact_missing_files(tmp_path)
    assert ok, detail


def test_missing_reason_refusal_quotes_anchored_remedy(tmp_path):
    ok, detail = bench._probe_exact_missing_reason(tmp_path)
    assert ok, detail


def test_printed_missing_reason_command_executes_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_printed(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_script_and_live_source_drops_legacy(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
