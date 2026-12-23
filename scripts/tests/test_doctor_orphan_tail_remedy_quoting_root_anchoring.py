"""E-483: doctor's overflow orphan-key remedy is one runnable anchored command.

The bench `scripts/bench/bench_doctor_orphan_tail_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_doctor_orphan_tail_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_overflow_tail_command_is_exact_and_anchored_for_spaced_roots(tmp_path):
    ok, detail = bench._probe_exact_tail(tmp_path)
    assert ok, detail


def test_overflow_tail_command_executes_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_tail(tmp_path)
    assert ok, detail


def test_live_source_and_plugin_emit_the_multi_key_tail_command(tmp_path):
    ok, detail = bench._probe_live_source_and_plugin(tmp_path)
    assert ok, detail


def test_healthy_board_stays_command_free_with_tail_invariants(tmp_path):
    ok, detail = bench._probe_healthy_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
