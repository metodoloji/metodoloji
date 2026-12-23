"""E-484: fallback remedies single-quote metachar paths and anchors.

The bench `scripts/bench/bench_fallback_remedy_metachar_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_fallback_remedy_metachar_quoting_root_anchoring as bench  # noqa: E402


def test_fresh_bootstrap_quotes_metachar_plugin_and_root(tmp_path):
    ok, detail = bench._probe_bootstrap_fresh(tmp_path)
    assert ok, detail


def test_broken_init_bootstrap_repair_quotes_metachar_paths(tmp_path):
    ok, detail = bench._probe_bootstrap_repair(tmp_path)
    assert ok, detail


def test_key_missing_bootstrap_init_secret_quotes_metachar_paths(tmp_path):
    ok, detail = bench._probe_bootstrap_key(tmp_path)
    assert ok, detail


def test_check_plugin_fallbacks_quote_metachar_paths_and_execute(tmp_path):
    ok, detail = bench._probe_check_plugin(tmp_path)
    assert ok, detail


def test_live_sources_keep_single_quotes_and_two_roots_deterministic(tmp_path):
    ok, detail = bench._probe_sources_and_determinism(tmp_path)
    assert ok, detail
