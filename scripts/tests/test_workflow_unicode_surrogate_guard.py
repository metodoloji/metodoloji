"""E-594: lone Unicode surrogates in workflow JSON are refused, unresolvable or corrupt.

The bench `scripts/bench/bench_workflow_unicode_surrogate_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_unicode_surrogate_guard as bench  # noqa: E402


def test_authored_spec_surrogates_refused(tmp_path):
    ok, detail = bench._probe_authored_spec_surrogates_refused(tmp_path)
    assert ok, detail


def test_saved_spec_surrogates_degrade(tmp_path):
    ok, detail = bench._probe_saved_spec_surrogates_degrade(tmp_path)
    assert ok, detail


def test_fallback_and_both_sources_malformed(tmp_path):
    ok, detail = bench._probe_fallback_and_both_sources_malformed(tmp_path)
    assert ok, detail


def test_state_surrogates_corrupt(tmp_path):
    ok, detail = bench._probe_state_surrogates_corrupt(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_advisory_and_command_free_refusal(tmp_path):
    ok, detail = bench._probe_advisory_and_command_free_refusal(tmp_path)
    assert ok, detail
