"""E-475: check-handoff diagnostic remedies quote anchored runnable commands.

The bench `scripts/bench/bench_check_handoff_diagnostics_remedy_quoting_root_anchoring.py`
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

import bench_check_handoff_diagnostics_remedy_quoting_root_anchoring as bench  # noqa: E402


@pytest.fixture(autouse=True)
def _restore_module():
    yield
    bench._restore()


def test_exact_quoted_anchored_diagnostic_remedies_for_spaced_roots(tmp_path):
    ok, detail = bench._probe_exact_commands(tmp_path)
    assert ok, detail


def test_printed_diagnostic_remedy_commands_execute_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute_commands(tmp_path)
    assert ok, detail


def test_bounded_board_read_errors_anchor_runnable_orient_digest(tmp_path):
    ok, detail = bench._probe_bounded_reads(tmp_path)
    assert ok, detail


def test_cli_project_root_forwards_into_diagnostic_remedies(tmp_path):
    ok, detail = bench._probe_cli_project_root(tmp_path)
    assert ok, detail


def test_benign_output_command_free_and_source_drops_legacy(tmp_path):
    ok, detail = bench._probe_benign_and_source(tmp_path)
    assert ok, detail
    source = (PLUGIN / "scripts" / "check-handoff.py").read_text(
        encoding="utf-8")
    for token in ("def _plugin_cmd(", "def _board_cmd(",
                  "check_digest_first(project_root)",
                  "check_targeted_config_reads(project_root)",
                  "check_no_module_dump_in_skills(project_root)",
                  "check_bounded_board_reads(project_root)"):
        assert token in source


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
