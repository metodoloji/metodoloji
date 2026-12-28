"""E-584: single-pass workflow placeholder expansion.

The bench `scripts/bench/bench_workflow_placeholder_single_pass.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_placeholder_single_pass as bench  # noqa: E402


def test_artifact_in_slug_root(tmp_path):
    ok, detail = bench._probe_artifact_in_slug_root(tmp_path)
    assert ok, detail


def test_artifact_in_metodoloji_root_root(tmp_path):
    ok, detail = bench._probe_artifact_in_metodoloji_root_root(tmp_path)
    assert ok, detail


def test_command_in_slug_root(tmp_path):
    ok, detail = bench._probe_command_in_slug_root(tmp_path)
    assert ok, detail


def test_direct_single_pass(tmp_path):
    ok, detail = bench._probe_direct_single_pass(tmp_path)
    assert ok, detail


def test_sibling_runs_mixed_placeholder(tmp_path):
    ok, detail = bench._probe_sibling_runs_mixed_placeholder(tmp_path)
    assert ok, detail


def test_refusal_deterministic_and_state_preserved(tmp_path):
    ok, detail = bench._probe_refusal_deterministic_and_state_preserved(tmp_path)
    assert ok, detail
