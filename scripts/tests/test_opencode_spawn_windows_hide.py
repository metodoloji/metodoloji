"""E-579: the OpenCode bridge spawns Python with a hidden console.

The bench `scripts/bench/bench_opencode_spawn_windows_hide.py` is the measured
contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_opencode_spawn_windows_hide as bench  # noqa: E402


def test_runtime_calls_guarded():
    ok, detail = bench._probe_runtime_calls_guarded(PLUGIN)
    assert ok, detail


def test_resolve_python_guarded():
    ok, detail = bench._probe_resolve_python_guarded(PLUGIN)
    assert ok, detail


def test_spawn_engine_guarded():
    ok, detail = bench._probe_spawn_engine_guarded(PLUGIN)
    assert ok, detail


def test_run_plugin_script_guarded():
    ok, detail = bench._probe_run_plugin_script_guarded(PLUGIN)
    assert ok, detail


def test_all_plugin_calls_guarded():
    ok, detail = bench._probe_all_plugin_calls_guarded(PLUGIN)
    assert ok, detail


def test_runtime_module_shape():
    ok, detail = bench._probe_runtime_module_shape(PLUGIN)
    assert ok, detail
