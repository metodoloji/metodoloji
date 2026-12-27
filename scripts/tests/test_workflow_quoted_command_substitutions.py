"""E-546: workflow CLI invocations inside quoted command substitutions.

The bench `scripts/bench/bench_workflow_quoted_command_substitutions.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_quoted_command_substitutions as bench  # noqa: E402


def test_double_quoted_dollar_substitution_detected(tmp_path):
    ok, detail = bench._probe_double_quoted_dollar_substitution_detected(tmp_path)
    assert ok, detail


def test_double_quoted_backtick_substitution_detected(tmp_path):
    ok, detail = bench._probe_double_quoted_backtick_substitution_detected(tmp_path)
    assert ok, detail


def test_nested_wrapper_quoted_substitution_detected(tmp_path):
    ok, detail = bench._probe_nested_wrapper_quoted_substitution_detected(tmp_path)
    assert ok, detail


def test_compound_quoted_substitutions_preserve_order(tmp_path):
    ok, detail = bench._probe_compound_quoted_substitutions_preserve_order(tmp_path)
    assert ok, detail


def test_prefixed_and_noisy_substitutions_resolve(tmp_path):
    ok, detail = bench._probe_prefixed_and_noisy_substitutions_resolve(tmp_path)
    assert ok, detail


def test_literal_and_readonly_substitutions_silent(tmp_path):
    ok, detail = bench._probe_literal_and_readonly_substitutions_silent(tmp_path)
    assert ok, detail
