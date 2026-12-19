"""E-373: direction liveness closure treats retired intermediates as withdrawn.

The bench `scripts/bench/bench_direction_retired_closure.py` is the measured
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


def _base(root):
    bb.write_key(str(root), "direction", "north", type_="direction")
    bb.write_key(str(root), "story.1", "v", type_="state", hot=True)


def _drift_warned(doc):
    return any("direction drift" in w for w in doc.get("signal_warnings", []))


def test_retired_intermediates_do_not_link_hot_to_direction(tmp_path):
    for name, build in (
        ("canvas", lambda r: (
            bb.canvas_create(str(r), "m"),
            bb.link(str(r), "story.1", "canvas:m", "relates"),
            bb.link(str(r), "canvas:m", "direction", "informs"),
            bb.retire(str(r), "m", reason="old"),
        )),
        ("key", lambda r: (
            bb.write_key(str(r), "mid", "v"),
            bb.link(str(r), "story.1", "mid", "relates"),
            bb.link(str(r), "mid", "direction", "informs"),
            bb.retire(str(r), "mid", reason="old"),
        )),
    ):
        root = tmp_path / name
        root.mkdir()
        _base(root)
        build(root)
        doc = bb.doctor(str(root))
        assert doc["checks"]["direction"]["linked_to_hot"] is False, name
        assert _drift_warned(doc), name


def test_live_intermediates_and_direct_links_still_link(tmp_path):
    for name, build in (
        ("direct", lambda r: bb.link(str(r), "story.1", "direction", "informs")),
        ("live_key", lambda r: (
            bb.write_key(str(r), "mid", "v"),
            bb.link(str(r), "story.1", "mid", "relates"),
            bb.link(str(r), "mid", "direction", "informs"),
        )),
        ("live_canvas", lambda r: (
            bb.canvas_create(str(r), "m"),
            bb.link(str(r), "story.1", "canvas:m", "relates"),
            bb.link(str(r), "canvas:m", "direction", "informs"),
        )),
    ):
        root = tmp_path / name
        root.mkdir()
        _base(root)
        build(root)
        doc = bb.doctor(str(root))
        assert doc["checks"]["direction"]["linked_to_hot"] is True, name
        assert not _drift_warned(doc), name
