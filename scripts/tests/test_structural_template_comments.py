"""E-623: HTML comments in STRUCT fields are documentation, not value.

The bench `scripts/bench/bench_structural_template_comments.py` is the measured
contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_structural_template_comments as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


def test_filled_template_allows_write_and_backs_story(results):
    assert results[0]["ok"], results[0]
    assert results[1]["ok"], results[1]


def test_template_fields_parse_clean(results):
    assert results[2]["ok"], results[2]
    assert results[3]["ok"], results[3]


def test_inline_comment_status_allows_write(results):
    assert results[4]["ok"], results[4]


def test_multiline_scope_and_frontmatter_refusal_still_hold(results):
    assert results[5]["ok"], results[5]
    assert results[6]["ok"], results[6]
