"""E-379: key and canvas cap eviction drop incident graph links.

The bench `scripts/bench/bench_cap_eviction_link_cleanup.py` is the measured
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


def test_key_cap_eviction_drops_incident_links(tmp_path):
    bb.write_key(str(tmp_path), "old", "v")
    bb.write_key(str(tmp_path), "keep", "v", hot=True)
    bb.write_key(str(tmp_path), "status", "in-progress")
    bb.link(str(tmp_path), "old", "keep", "relates")
    bb.link(str(tmp_path), "status", "old", "relates")
    bb.link(str(tmp_path), "keep", "status", "informs")
    bb.retire(str(tmp_path), "old", reason="done")
    for i in range(bb.MAX_KEYS + 1):
        bb.write_key(str(tmp_path), f"x{i:04d}", "v")
    board = bb.read_board(str(tmp_path))
    assert "old" not in board["keys"]
    assert "keep" in board["keys"]
    assert not any("old" in (l["a"], l["b"]) for l in board["links"])
    assert any(l["a"] == "keep" and l["b"] == "status" for l in board["links"])
    assert "old" not in [n["node"] for n in bb.neighbors(str(tmp_path), "keep")]
    assert bb.doctor(str(tmp_path))["checks"]["graph"]["orphans"] == []
    assert bb.retired_map(str(tmp_path)) == {}
    bb.rebuild(str(tmp_path))
    board = bb.read_board(str(tmp_path))
    assert not any("old" in (l["a"], l["b"]) for l in board["links"])


def test_canvas_cap_eviction_drops_incident_links(tmp_path):
    bb.write_key(str(tmp_path), "k", "v", hot=True)
    bb.canvas_create(str(tmp_path), "old", grid="8x8")
    bb.canvas_create(str(tmp_path), "keep", grid="8x8", focus=True)
    bb.link(str(tmp_path), "canvas:old", "k", "relates")
    bb.link(str(tmp_path), "k", "canvas:old", "informs")
    bb.link(str(tmp_path), "k", "canvas:keep", "relates")
    bb.retire(str(tmp_path), "old", reason="done")
    for i in range(bb.MAX_CANVASES):
        bb.canvas_create(str(tmp_path), f"x{i:04d}", grid="8x8")
    board = bb.read_board(str(tmp_path))
    assert "old" not in board["canvases"]
    assert "keep" in board["canvases"] and board["hot_canvas"] == "keep"
    assert not any("canvas:old" in (l["a"], l["b"]) for l in board["links"])
    assert any(l["a"] == "k" and l["b"] == "canvas:keep" for l in board["links"])
    assert bb.doctor(str(tmp_path))["checks"]["graph"]["orphans"] == []
    assert bb.retired_map(str(tmp_path)) == {}
    bb.rebuild(str(tmp_path))
    board = bb.read_board(str(tmp_path))
    assert not any("canvas:old" in (l["a"], l["b"]) for l in board["links"])
    assert bb.doctor(str(tmp_path))["checks"]["drift"]["in_sync"] is True
