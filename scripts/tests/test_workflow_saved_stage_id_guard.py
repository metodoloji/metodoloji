"""E-601: a saved spec cannot use a malformed, duplicate or reserved stage id.

The bench `scripts/bench/bench_workflow_saved_stage_id_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_saved_stage_id_guard as bench  # noqa: E402


def test_load_spec_rejects_malformed_stage_ids(tmp_path):
    ok, detail = bench._probe_load_spec_rejects_malformed_stage_ids(tmp_path)
    assert ok, detail


def test_reserved_end_refused_without_writes(tmp_path):
    ok, detail = bench._probe_reserved_end_refused_without_writes(tmp_path)
    assert ok, detail


def test_cli_surfaces_no_traceback_and_missing_spec(tmp_path):
    ok, detail = bench._probe_cli_surfaces_no_traceback_and_missing_spec(tmp_path)
    assert ok, detail


def test_poisoned_primary_falls_back_to_valid_spec_file(tmp_path):
    ok, detail = bench._probe_poisoned_primary_falls_back_to_valid_spec_file(tmp_path)
    assert ok, detail


def test_valid_ids_and_healthy_sibling(tmp_path):
    ok, detail = bench._probe_valid_ids_and_healthy_sibling(tmp_path)
    assert ok, detail


def test_deterministic_path_free_and_audit_silent(tmp_path):
    ok, detail = bench._probe_deterministic_path_free_and_audit_silent(tmp_path)
    assert ok, detail
