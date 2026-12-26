"""E-533: one write cascades through every satisfied artifact stage.

The bench `scripts/bench/bench_workflow_kernel_auto_advance_cascade.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_kernel_auto_advance_cascade as bench  # noqa: E402


def test_seo_cascade_completes(tmp_path):
    ok, detail = bench._probe_seo_cascade_completes(tmp_path)
    assert ok, detail


def test_audit_announces_cascade(tmp_path):
    ok, detail = bench._probe_audit_announces_cascade(tmp_path)
    assert ok, detail


def test_partial_artifact_stops(tmp_path):
    ok, detail = bench._probe_partial_artifact_stops(tmp_path)
    assert ok, detail


def test_refusal_surfaces_and_stops(tmp_path):
    ok, detail = bench._probe_refusal_surfaces_and_stops(tmp_path)
    assert ok, detail


def test_cycle_terminates(tmp_path):
    ok, detail = bench._probe_cycle_terminates(tmp_path)
    assert ok, detail


def test_determinism_and_corrupt_sibling(tmp_path):
    ok, detail = bench._probe_determinism_and_corrupt_sibling(tmp_path)
    assert ok, detail
