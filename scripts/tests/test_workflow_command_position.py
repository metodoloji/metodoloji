"""E-542: workflow CLI launch-head command position.

The bench `scripts/bench/bench_workflow_command_position.py` is the measured
contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_command_position as bench  # noqa: E402


def test_unquoted_launcher_args_silent(tmp_path):
    ok, detail = bench._probe_unquoted_launcher_args_silent(tmp_path)
    assert ok, detail


def test_real_launcher_chains_detected(tmp_path):
    ok, detail = bench._probe_real_launcher_chains_detected(tmp_path)
    assert ok, detail


def test_prefixed_shell_wrappers_detected(tmp_path):
    ok, detail = bench._probe_prefixed_shell_wrappers_detected(tmp_path)
    assert ok, detail


def test_nested_prefixed_wrapper_launch_chain(tmp_path):
    ok, detail = bench._probe_nested_prefixed_wrapper_launch_chain(tmp_path)
    assert ok, detail


def test_readonly_and_query_forms_silent(tmp_path):
    ok, detail = bench._probe_readonly_and_query_forms_silent(tmp_path)
    assert ok, detail


def test_prefixed_wrapper_complete_cascade_notice(tmp_path):
    ok, detail = bench._probe_prefixed_wrapper_complete_cascade_notice(tmp_path)
    assert ok, detail
