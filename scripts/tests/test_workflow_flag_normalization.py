"""E-563: branch flag keys/values are trimmed and blank keys are refused.

The bench `scripts/bench/bench_workflow_flag_normalization.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_flag_normalization as bench  # noqa: E402


def test_when_keys_validated(tmp_path):
    ok, detail = bench._probe_when_keys_validated(tmp_path)
    assert ok, detail


def test_flag_trims_and_routes(tmp_path):
    ok, detail = bench._probe_flag_trims_and_routes(tmp_path)
    assert ok, detail


def test_create_and_flag_agree(tmp_path):
    ok, detail = bench._probe_create_and_flag_agree(tmp_path)
    assert ok, detail


def test_blank_keys_refused_with_precedence(tmp_path):
    ok, detail = bench._probe_blank_keys_refused_with_precedence(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_refusals_command_free(tmp_path):
    ok, detail = bench._probe_refusals_command_free(tmp_path)
    assert ok, detail
