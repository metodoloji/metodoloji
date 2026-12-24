"""E-499: create-record malformed --id/--field refusals quote anchored commands.

The bench `scripts/bench/bench_create_record_shape_refusal_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_create_record_shape_refusal_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_exact_malformed_id_command_for_spaced_root(tmp_path):
    ok, detail = bench._probe_exact_id(tmp_path)
    assert ok, detail


def test_exact_malformed_field_command_for_spaced_root(tmp_path):
    ok, detail = bench._probe_exact_field(tmp_path)
    assert ok, detail


def test_printed_id_command_executes_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_id(tmp_path)
    assert ok, detail


def test_printed_field_command_executes_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_field(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_script_path_and_stays_clean(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
