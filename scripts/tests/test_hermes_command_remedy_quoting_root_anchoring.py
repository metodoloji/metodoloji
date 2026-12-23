"""E-481: Hermes slash-command remedies quote anchored script and project paths.

The bench `scripts/bench/bench_hermes_command_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_hermes_command_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_add_prints_exact_quoted_anchored_finalize_command(tmp_path):
    ok, detail = bench._probe_add_exact(tmp_path)
    assert ok, detail


def test_printed_finalize_command_executes_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_add_execute(tmp_path)
    assert ok, detail


def test_add_usage_keeps_quoted_anchor_and_placeholder(tmp_path):
    ok, detail = bench._probe_usage(tmp_path)
    assert ok, detail


def test_digest_missing_gate_key_prints_and_runs_quoted_init_secret(tmp_path):
    ok, detail = bench._probe_digest_key(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_commands_and_runs_them(tmp_path):
    ok, detail = bench._probe_copied_plugin(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_source_drops_legacy(tmp_path):
    ok, detail = bench._probe_two_roots_and_source(tmp_path)
    assert ok, detail
