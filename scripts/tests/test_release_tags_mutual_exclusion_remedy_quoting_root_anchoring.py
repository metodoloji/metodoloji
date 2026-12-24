"""E-500: release-tags' --plan/--apply refusal quotes an anchored command.

The bench `scripts/bench/bench_release_tags_mutual_exclusion_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_release_tags_mutual_exclusion_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_exact_mutual_exclusion_refusal_command_for_spaced_repo(tmp_path):
    ok, detail = bench._probe_exact_refusal(tmp_path)
    assert ok, detail


def test_printed_mutual_exclusion_remedy_executes_from_another_spaced_cwd(tmp_path):
    ok, detail = bench._probe_execute_printed(tmp_path)
    assert ok, detail


def test_refusal_preserves_push_remote_and_move_flags(tmp_path):
    ok, detail = bench._probe_flag_preservation(tmp_path)
    assert ok, detail


def test_copied_plugin_quotes_its_own_script_path_and_runs(tmp_path):
    ok, detail = bench._probe_copied_plugin(tmp_path)
    assert ok, detail


def test_source_invariants_and_benign_outputs_stay_clean(tmp_path):
    ok, detail = bench._probe_source_and_benign(tmp_path)
    assert ok, detail


def test_two_repos_repeat_deterministically_and_stay_isolated(tmp_path):
    ok, detail = bench._probe_two_roots_deterministic(tmp_path)
    assert ok, detail
