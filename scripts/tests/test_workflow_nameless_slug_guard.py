"""E-557: nameless workflow slugs are refused before writing.

The bench `scripts/bench/bench_workflow_nameless_slug_guard.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_workflow_nameless_slug_guard as bench  # noqa: E402


def test_nameless_slugs_refused(tmp_path):
    ok, detail = bench._probe_nameless_slugs_refused(tmp_path)
    assert ok, detail


def test_valid_slugs_still_work(tmp_path):
    ok, detail = bench._probe_valid_slugs_still_work(tmp_path)
    assert ok, detail


def test_existing_sibling_untouched(tmp_path):
    ok, detail = bench._probe_existing_sibling_untouched(tmp_path)
    assert ok, detail


def test_spec_precedence(tmp_path):
    ok, detail = bench._probe_spec_precedence(tmp_path)
    assert ok, detail


def test_deterministic_isolated(tmp_path):
    ok, detail = bench._probe_deterministic_isolated(tmp_path)
    assert ok, detail


def test_refusals_command_free(tmp_path):
    ok, detail = bench._probe_refusals_command_free(tmp_path)
    assert ok, detail
