"""E-485: check-plugin §1b dispatch-locator drift remedy quotes anchored paths.

The bench `scripts/bench/bench_check_plugin_dispatch_drift_remedy_quoting_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surface.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_check_plugin_dispatch_drift_remedy_quoting_root_anchoring as bench  # noqa: E402


def test_exact_quoted_anchored_dispatch_drift_remedy_on_metachar_paths(tmp_path):
    ok, detail = bench._probe_exact(tmp_path)
    assert ok, detail


def test_printed_dispatch_drift_remedy_repairs_hooks_from_another_cwd(tmp_path):
    ok, detail = bench._probe_execute(tmp_path)
    assert ok, detail


def test_live_check_plugin_keeps_shared_quoted_sync_repair_helper(tmp_path):
    ok, detail = bench._probe_sources(tmp_path)
    assert ok, detail


def test_repeated_dispatch_drift_diagnostics_stay_deterministic_and_rooted(tmp_path):
    ok, detail = bench._probe_determinism(tmp_path)
    assert ok, detail
