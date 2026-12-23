"""E-473: check-handoff traceability remedies quote anchored runnable commands.

The bench `scripts/bench/bench_check_handoff_traceability_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_check_handoff_traceability_remedy_quoting_root_anchoring as bench  # noqa: E402


@pytest.fixture(autouse=True)
def _restore_module():
    yield
    bench._restore()


def test_exact_quoted_anchored_remedies_for_spaced_roots(tmp_path):
    ok, detail = bench._probe_exact_commands(tmp_path)
    assert ok, detail


def test_printed_remedy_commands_execute_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute_commands(tmp_path)
    assert ok, detail


def test_multiple_missing_entries_join_into_runnable_commands(tmp_path):
    ok, detail = bench._probe_multiple_commands(tmp_path)
    assert ok, detail


def test_cli_project_root_forwards_into_quoted_remedies(tmp_path):
    ok, detail = bench._probe_cli_project_root(tmp_path)
    assert ok, detail


def test_benign_output_command_free_and_source_drops_legacy(tmp_path):
    ok, detail = bench._probe_benign_and_source(tmp_path)
    assert ok, detail
    source = (PLUGIN / "scripts" / "check-handoff.py").read_text(
        encoding="utf-8")
    for token in ("def _board_cmd(", "def _quote_arg(", "shlex.quote(",
                  "check(ns.project_root)"):
        assert token in source


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
