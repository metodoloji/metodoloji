"""E-540: shell-token workflow CLI parser hardening.

The bench `scripts/bench/bench_workflow_cli_parser_hardening.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_cli_parser_hardening as bench  # noqa: E402


def test_compact_separators_audit_and_guard(tmp_path):
    ok, detail = bench._probe_compact_separators_audit_and_guard(tmp_path)
    assert ok, detail


def test_wrapper_scripts_audit_and_guard(tmp_path):
    ok, detail = bench._probe_wrapper_scripts_audit_and_guard(tmp_path)
    assert ok, detail


def test_interpreter_and_assignment_variants(tmp_path):
    ok, detail = bench._probe_interpreter_and_assignment_variants(tmp_path)
    assert ok, detail


def test_prose_wrapper_and_lookalike_silent(tmp_path):
    ok, detail = bench._probe_prose_wrapper_and_lookalike_silent(tmp_path)
    assert ok, detail


def test_readonly_fast_exit_preserved(tmp_path):
    ok, detail = bench._probe_readonly_fast_exit_preserved(tmp_path)
    assert ok, detail


def test_global_option_compound_cascade(tmp_path):
    ok, detail = bench._probe_global_option_compound_cascade(tmp_path)
    assert ok, detail
