"""E-553: evidence shape validation in workflow specs.

The bench `scripts/bench/bench_workflow_evidence_shape_validation.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_evidence_shape_validation as bench  # noqa: E402


def test_malformed_artifact_evidence(tmp_path):
    ok, detail = bench._probe_malformed_artifact_evidence(tmp_path)
    assert ok, detail


def test_malformed_command_evidence(tmp_path):
    ok, detail = bench._probe_malformed_command_evidence(tmp_path)
    assert ok, detail


def test_create_refuses_before_writing(tmp_path):
    ok, detail = bench._probe_create_refuses_before_writing(tmp_path)
    assert ok, detail


def test_valid_command_run_completes_cleanly(tmp_path):
    ok, detail = bench._probe_valid_command_run_completes_cleanly(tmp_path)
    assert ok, detail


def test_builtins_and_artifact_run_work(tmp_path):
    ok, detail = bench._probe_builtins_and_artifact_run_work(tmp_path)
    assert ok, detail


def test_refusals_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_refusals_deterministic_isolated(tmp_path)
    assert ok, detail
