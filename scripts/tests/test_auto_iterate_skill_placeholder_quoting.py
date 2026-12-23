"""E-487: auto_iterate {skill} substitution quotes spaced/apostrophe paths.

The bench `scripts/bench/bench_auto_iterate_skill_placeholder_quoting.py` is
the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_auto_iterate_skill_placeholder_quoting as bench  # noqa: E402


def test_render_command_quotes_spaced_and_apostrophe_skill_path(tmp_path):
    ok, detail = bench._probe_render(tmp_path)
    assert ok, detail


def test_run_executes_eval_on_spaced_and_apostrophe_skill_path(tmp_path):
    ok, detail = bench._probe_run(tmp_path)
    assert ok, detail


def test_apply_improvement_rewrites_spaced_and_apostrophe_skill_path(tmp_path):
    ok, detail = bench._probe_improve(tmp_path)
    assert ok, detail


def test_main_passes_and_reverts_on_spaced_and_apostrophe_skill_path(tmp_path):
    ok, detail = bench._probe_main(tmp_path)
    assert ok, detail


def test_source_keeps_quoting_and_two_paths_render_deterministically(tmp_path):
    ok, detail = bench._probe_source(tmp_path)
    assert ok, detail
