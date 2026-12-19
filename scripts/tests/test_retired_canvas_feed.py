"""E-364: retired canvas receives no live watch feed and refuses new watches.

The bench `scripts/bench/bench_retired_canvas_feed.py` is the measured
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


def test_retired_canvas_gets_no_touch_cells_or_alerts(tmp_path):
    bb.canvas_create(str(tmp_path), "m")
    bb.canvas_watch(str(tmp_path), "m", "src/")
    bb.subscribe(str(tmp_path), "w", "canvas:*", channel="notes")
    bb.retire(str(tmp_path), "m", reason="done")
    ack = bb.canvas_touch(str(tmp_path), "src/a.py")
    assert "m" not in ack.get("canvases", [])
    assert bb.read_canvas(str(tmp_path), "m")["cells"] == {}
    assert [a for a in bb.read_board(str(tmp_path))["alerts"]
            if a.get("channel") == "notes"] == []


def test_canvas_watch_on_retired_canvas_is_refused(tmp_path):
    bb.canvas_create(str(tmp_path), "m")
    bb.retire(str(tmp_path), "m", reason="done")
    ack = bb.canvas_watch(str(tmp_path), "m", "lib/")
    assert ack["ok"] is False and ack["retired"] is True
    assert bb.read_canvas(str(tmp_path), "m").get("watch") == []


def test_active_canvas_still_receives_touch_and_watch(tmp_path):
    bb.canvas_create(str(tmp_path), "a")
    assert bb.canvas_watch(str(tmp_path), "a", "src/")["ok"] is True
    ack = bb.canvas_touch(str(tmp_path), "src/a.py")
    assert "a" in ack.get("canvases", [])
    assert "src/a.py" in bb.read_canvas(str(tmp_path), "a")["cells"]
