"""E-478: workflow cli_command fallback quotes anchored script and roots.

The bench `scripts/bench/bench_workflow_cli_fallback_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_cli_fallback_quoting_root_anchoring as bench  # noqa: E402


def test_exact_quoted_anchored_fallback_remedies_for_spaced_roots(tmp_path):
    ok, detail = bench._probe_exact_quoted_commands(tmp_path)
    assert ok, detail


def test_fallback_status_command_executes_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_from_spaced_cwd(tmp_path)
    assert ok, detail


def test_fallback_refusal_commands_quote_and_execute(tmp_path):
    ok, detail = bench._probe_refusal_fallback_commands(tmp_path)
    assert ok, detail


def test_fallback_matches_canonical_plugin_project_cmd(tmp_path):
    ok, detail = bench._probe_matches_canonical(tmp_path)
    assert ok, detail


def test_clean_output_command_free_and_source_invariants(tmp_path):
    ok, detail = bench._probe_benign_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
