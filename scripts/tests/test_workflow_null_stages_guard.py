"""E-596: treat saved specs with explicit null stages as unresolvable.

The bench `scripts/bench/bench_workflow_null_stages_guard.py` is the measured
contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_null_stages_guard as bench  # noqa: E402


def test_null_stages_degrade_reads(tmp_path):
    ok, detail = bench._probe_null_stages_degrade_reads(tmp_path)
    assert ok, detail


def test_null_stages_mutations_refuse(tmp_path):
    ok, detail = bench._probe_null_stages_mutations_refuse(tmp_path)
    assert ok, detail


def test_null_stages_fallback_and_missing_tolerated(tmp_path):
    ok, detail = bench._probe_null_stages_fallback_and_missing_tolerated(tmp_path)
    assert ok, detail


def test_other_malformed_stage_shapes(tmp_path):
    ok, detail = bench._probe_other_malformed_stage_shapes(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_advisory_and_command_free_refusal(tmp_path):
    ok, detail = bench._probe_advisory_and_command_free_refusal(tmp_path)
    assert ok, detail
