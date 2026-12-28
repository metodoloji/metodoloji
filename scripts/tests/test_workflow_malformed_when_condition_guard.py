"""E-589: malformed `when` conditions in a saved workflow spec are unresolvable, not a crash.

The bench `scripts/bench/bench_workflow_malformed_when_condition_guard.py` is
the measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_malformed_when_condition_guard as bench  # noqa: E402


def test_list_and_status_survive_malformed_when_specs(tmp_path):
    ok, detail = bench._probe_list_and_status_survive_malformed_when_specs(tmp_path)
    assert ok, detail


def test_malformed_when_conditions_no_tracebacks(tmp_path):
    ok, detail = bench._probe_malformed_when_conditions_no_tracebacks(tmp_path)
    assert ok, detail


def test_mutations_degrade_to_missing_spec(tmp_path):
    ok, detail = bench._probe_mutations_degrade_to_missing_spec(tmp_path)
    assert ok, detail


def test_fallback_and_both_sources_malformed(tmp_path):
    ok, detail = bench._probe_fallback_and_both_sources_malformed(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_advisory_and_command_free_refusal(tmp_path):
    ok, detail = bench._probe_advisory_and_command_free_refusal(tmp_path)
    assert ok, detail
