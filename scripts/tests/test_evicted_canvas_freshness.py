"""E-367: canvas cap eviction drops the evicted canvas's retirement marker.

The bench `scripts/bench/bench_evicted_canvas_freshness.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def test_evicted_retired_canvas_drops_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(bb, "MAX_CANVASES", 3)
    bb.canvas_create(str(tmp_path), "old")
    bb.retire(str(tmp_path), "old", reason="old")
    for i in range(3):
        bb.canvas_create(str(tmp_path), f"c{i}")
    board = bb.read_board(str(tmp_path))
    assert "old" not in board["canvases"]
    assert "old" not in board["retired"]
    assert "old" not in bb.retired_map(str(tmp_path))


def test_evicted_canvas_cleanup_keeps_other_metadata_and_replays(tmp_path, monkeypatch):
    monkeypatch.setattr(bb, "MAX_CANVASES", 3)
    bb.write_key(str(tmp_path), "prd.acme", "v")
    bb.retire(str(tmp_path), "prd.acme", reason="done")
    bb.canvas_create(str(tmp_path), "old")
    bb.retire(str(tmp_path), "old", reason="old")
    bb.canvas_create(str(tmp_path), "keep")
    bb.retire(str(tmp_path), "keep", reason="keep")
    bb.canvas_create(str(tmp_path), "c0")
    bb.canvas_create(str(tmp_path), "c1")
    board = bb.read_board(str(tmp_path))
    assert "old" not in board["retired"]
    assert "keep" in board["retired"]
    assert "prd.acme" in board["retired"]
    bb.rebuild(str(tmp_path))
    assert "old" not in bb.read_board(str(tmp_path))["retired"]
