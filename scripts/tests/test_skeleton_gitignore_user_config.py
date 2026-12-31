"""E-640: install ignores the project personal config layer.

The bench `scripts/bench/bench_skeleton_gitignore_user_config.py` is the
measured contract; these tests pin the same probes on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_skeleton_gitignore_user_config as bench  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return bench._probes(bench.ROOT)


@pytest.mark.parametrize("index", range(8))
def test_skeleton_gitignore_user_config_probes(results, index):
    assert results[index]["ok"], results[index]
