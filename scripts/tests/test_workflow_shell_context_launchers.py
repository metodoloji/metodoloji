"""E-545: workflow CLI invocations behind launchers and shell grammar.

The bench `scripts/bench/bench_workflow_shell_context_launchers.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_shell_context_launchers as bench  # noqa: E402


def test_resource_launchers_detected(tmp_path):
    ok, detail = bench._probe_resource_launchers_detected(tmp_path)
    assert ok, detail


def test_shell_reserved_contexts_detected(tmp_path):
    ok, detail = bench._probe_shell_reserved_contexts_detected(tmp_path)
    assert ok, detail


def test_backtick_substitution_detected(tmp_path):
    ok, detail = bench._probe_backtick_substitution_detected(tmp_path)
    assert ok, detail


def test_launcher_wrapper_chains_resolve(tmp_path):
    ok, detail = bench._probe_launcher_wrapper_chains_resolve(tmp_path)
    assert ok, detail


def test_hidden_timeout_wrapper_cascades(tmp_path):
    ok, detail = bench._probe_hidden_timeout_wrapper_cascades(tmp_path)
    assert ok, detail


def test_wrapped_prose_and_readonly_silent(tmp_path):
    ok, detail = bench._probe_wrapped_prose_and_readonly_silent(tmp_path)
    assert ok, detail
