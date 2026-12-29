"""E-598: ids are one bare token — a trailing newline is malformed.

The bench `scripts/bench/bench_workflow_newline_id_guard.py` is the measured
contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_newline_id_guard as bench  # noqa: E402


def test_validate_rejects_newline_ids(tmp_path):
    ok, detail = bench._probe_validate_rejects_newline_ids(tmp_path)
    assert ok, detail


def test_cli_refuses_newline_spec_and_writes_nothing(tmp_path):
    ok, detail = bench._probe_cli_refuses_newline_spec_and_writes_nothing(tmp_path)
    assert ok, detail


def test_builtin_newline_id_refused(tmp_path):
    ok, detail = bench._probe_builtin_newline_id_refused(tmp_path)
    assert ok, detail


def test_valid_ids_and_builtins_still_work(tmp_path):
    ok, detail = bench._probe_valid_ids_and_builtins_still_work(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_audit_and_command_free_refusal(tmp_path):
    ok, detail = bench._probe_audit_and_command_free_refusal(tmp_path)
    assert ok, detail
