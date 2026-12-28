"""E-582: duplicate --flag key guard.

The bench `scripts/bench/bench_workflow_duplicate_flag_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_duplicate_flag_guard as bench  # noqa: E402


def test_cli_refuses_duplicate_flags(tmp_path):
    ok, detail = bench._probe_cli_refuses_duplicate_flags(tmp_path)
    assert ok, detail


def test_refusal_preserves_sibling_and_malformed(tmp_path):
    ok, detail = bench._probe_refusal_preserves_sibling_and_malformed(tmp_path)
    assert ok, detail


def test_engine_refuses_trimmed_key_collision(tmp_path):
    ok, detail = bench._probe_engine_refuses_trimmed_key_collision(tmp_path)
    assert ok, detail


def test_precedence_and_separate_flag_write(tmp_path):
    ok, detail = bench._probe_precedence_and_separate_flag_write(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_refusals_command_free(tmp_path):
    ok, detail = bench._probe_refusals_command_free(tmp_path)
    assert ok, detail
