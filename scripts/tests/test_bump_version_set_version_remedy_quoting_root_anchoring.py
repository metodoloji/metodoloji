"""E-486: bump-version declared-line refusals quote an anchored --set-version command.

The bench `scripts/bench/bench_bump_version_set_version_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_bump_version_set_version_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_position_on_declared_line_prints_exact_quoted_remedy(tmp_path):
    ok, detail = bench._probe_exact_position(tmp_path)
    assert ok, detail


def test_by_on_declared_line_prints_exact_quoted_remedy(tmp_path):
    ok, detail = bench._probe_exact_by(tmp_path)
    assert ok, detail


def test_printed_set_version_command_executes_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_printed(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_script_and_clean_output_stays_command_free(tmp_path):
    ok, detail = bench._probe_copied_plugin_and_source(tmp_path)
    assert ok, detail


def test_two_roots_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
