"""E-377: forgetting a key drops its incident graph links.

The bench `scripts/bench/bench_forget_link_cleanup.py` is the measured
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


def test_forget_drops_incident_links_and_keeps_others(tmp_path):
    bb.write_key(str(tmp_path), "old", "v")
    bb.write_key(str(tmp_path), "a", "v")
    bb.write_key(str(tmp_path), "b", "v")
    bb.link(str(tmp_path), "old", "a", "relates")
    bb.link(str(tmp_path), "a", "old", "informs")
    bb.link(str(tmp_path), "a", "b", "relates")
    bb.forget_key(str(tmp_path), "old")
    links = bb.read_board(str(tmp_path))["links"]
    assert not any("old" in (l["a"], l["b"]) for l in links)
    assert any(l["a"] == "a" and l["b"] == "b" for l in links)
    assert [n["node"] for n in bb.neighbors(str(tmp_path), "a")] == ["b"]
    assert bb.doctor(str(tmp_path))["checks"]["graph"]["orphans"] == []
    bb.rebuild(str(tmp_path))
    links = bb.read_board(str(tmp_path))["links"]
    assert not any("old" in (l["a"], l["b"]) for l in links)


def test_forget_drops_canvas_link_and_keeps_other_edges(tmp_path):
    bb.write_key(str(tmp_path), "old", "v")
    bb.canvas_create(str(tmp_path), "m")
    bb.write_key(str(tmp_path), "a", "v")
    bb.link(str(tmp_path), "old", "canvas:m", "relates")
    bb.link(str(tmp_path), "a", "canvas:m", "informs")
    bb.forget_key(str(tmp_path), "old")
    links = bb.read_board(str(tmp_path))["links"]
    assert not any("old" in (l["a"], l["b"]) for l in links)
    assert any(l["a"] == "a" and l["b"] == "canvas:m" for l in links)
