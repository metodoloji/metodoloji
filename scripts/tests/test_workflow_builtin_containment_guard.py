"""E-597: --builtin names a shipped id, never a path outside the builtin dir.

The bench `scripts/bench/bench_workflow_builtin_containment_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_builtin_containment_guard as bench  # noqa: E402


def test_absolute_path_refused(tmp_path):
    ok, detail = bench._probe_absolute_path_refused(tmp_path)
    assert ok, detail


def test_traversal_and_path_spellings_refused(tmp_path):
    ok, detail = bench._probe_traversal_and_path_spellings_refused(tmp_path)
    assert ok, detail


def test_unknown_id_clean_refusal(tmp_path):
    ok, detail = bench._probe_unknown_id_clean_refusal(tmp_path)
    assert ok, detail


def test_valid_builtins_and_invalid_refusal(tmp_path):
    ok, detail = bench._probe_valid_builtins_and_invalid_refusal(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_audit_and_command_free_refusal(tmp_path):
    ok, detail = bench._probe_audit_and_command_free_refusal(tmp_path)
    assert ok, detail
