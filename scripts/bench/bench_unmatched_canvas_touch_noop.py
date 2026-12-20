#!/usr/bin/env python3
"""bench_unmatched_canvas_touch_noop — is an unmatched canvas_touch a silent no-op?

    python3 scripts/bench/bench_unmatched_canvas_touch_noop.py --samples docs/experiments/E-392/raw/samples.jsonl
    python3 scripts/bench/bench_unmatched_canvas_touch_noop.py --broken   # rule-7 control

Probes:
  1. canvas_touch on a board with no canvases returns ok true touched 0 canvases empty and appends no event
  2. canvas_touch whose path matches no watched prefix writes no last_tool key, no auto cell and no alert
  3. repeated unmatched canvas_touch calls leave event count, key set and rebuild drift unchanged
  4. canvas_touch matching only a retired canvas is a no-op without event or last_tool stamp
  5. canvas_touch matching an active watched canvas still appends tool plus canvas_touch events, stamps last_tool.<tool>, lands the auto cell with the tool prefix and lists the canvas touched
  6. a matching touch survives snapshot loss via event-log replay with identical keys and cells and doctor drift in sync
  7. preserved invariant: an unmatched canvas_touch never overwrites an existing last_tool.<tool> stamp or routes alerts
  8. preserved invariant: stamp_tool_event called directly with no watched canvases still appends its tool event and stamps last_tool.<tool>, and a blank canvas_touch path is refused without an event

`--broken` disables the no-op event guard so unmatched canvas_touch calls
append a tool event and write last_tool.<tool>, as the pre-fix path did.

The metric is `unmatched_canvas_touch_noop_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402

THRESHOLD = "unmatched_canvas_touch_noop_accuracy == 1.0"

PROBE_NAMES = (
    "canvas_touch on a board with no canvases returns ok true touched 0 canvases empty and appends no event",
    "canvas_touch whose path matches no watched prefix writes no last_tool key, no auto cell and no alert",
    "repeated unmatched canvas_touch calls leave event count, key set and rebuild drift unchanged",
    "canvas_touch matching only a retired canvas is a no-op without event or last_tool stamp",
    "canvas_touch matching an active watched canvas still appends tool plus canvas_touch events, stamps last_tool.<tool>, lands the auto cell with the tool prefix and lists the canvas touched",
    "a matching touch survives snapshot loss via event-log replay with identical keys and cells and doctor drift in sync",
    "preserved invariant: an unmatched canvas_touch never overwrites an existing last_tool.<tool> stamp or routes alerts",
    "preserved invariant: stamp_tool_event called directly with no watched canvases still appends its tool event and stamps last_tool.<tool>, and a blank canvas_touch path is refused without an event",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="unmatched-canvas-touch-noop-"))
    try:
        setup(root)
        result = action(root)
        ok, detail = check(root, result)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _no_setup(root):
    pass


def _active_watch(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_watch(str(root), "c", "docs/")


def _retired_watch(root):
    bb.canvas_create(str(root), "m")
    bb.canvas_watch(str(root), "m", "docs/")
    bb.retire(str(root), "m", reason="done")


def _active_watch_sub(root):
    _active_watch(root)
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")


def _with_prior_stamp(root):
    bb.stamp_tool_event(str(root), "file_editor", "docs/original.md")
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")


def _canvas_alerts(root):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == "notes"]


def _touch_no_board(root):
    mark = _events(root)
    ack = bb.canvas_touch(str(root), "docs/a.md", tool="watch")
    return {"ack": ack, "delta": _events(root) - mark,
            "keys": sorted(bb.read_board(str(root))["keys"])}


def _touch_unmatched(root):
    mark = _events(root)
    ack = bb.canvas_touch(str(root), "src/a.py", tool="dev")
    board = bb.read_board(str(root))
    return {"ack": ack, "delta": _events(root) - mark,
            "keys": sorted(board["keys"]),
            "cells": bb.read_canvas(str(root), "c")["cells"],
            "alerts": _canvas_alerts(str(root))}


def _touch_repeated(root):
    before_events = _events(root)
    before_keys = sorted(bb.read_board(str(root))["keys"])
    a = bb.canvas_touch(str(root), "src/one.py", tool="dev")
    b = bb.canvas_touch(str(root), "src/two.py", tool="dev")
    bb.rebuild(str(root))
    board = bb.read_board(str(root))
    return {"a": a, "b": b, "delta": _events(root) - before_events,
            "before_keys": before_keys, "after_keys": sorted(board["keys"]),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _touch_retired(root):
    mark = _events(root)
    ack = bb.canvas_touch(str(root), "docs/a.md", tool="dev")
    board = bb.read_board(str(root))
    return {"ack": ack, "delta": _events(root) - mark,
            "keys": sorted(board["keys"]),
            "cells": bb.read_canvas(str(root), "m")["cells"]}


def _touch_matching(root):
    mark = _events(root)
    ack = bb.canvas_touch(str(root), "docs/a.md", tool="dev")
    entries = _entries(str(root))[mark:]
    board = bb.read_board(str(root))
    cell = bb.read_canvas(str(root), "c")["cells"].get("docs/a.md")
    return {"ack": ack, "new_events": [e.get("event") for e in entries],
            "stamp": board["keys"].get("last_tool.dev"),
            "cell": cell, "alerts": _canvas_alerts(str(root))}


def _touch_replay(root):
    bb.canvas_touch(str(root), "docs/a.md", tool="dev")
    before_keys = bb.read_board(str(root))["keys"]
    before_cells = bb.read_canvas(str(root), "c")["cells"]
    snap = pathlib.Path(bb.board_paths(str(root))["snapshot"])
    if snap.exists():
        snap.unlink()
    bb.rebuild(str(root))
    after_keys = bb.read_board(str(root))["keys"]
    after_cells = bb.read_canvas(str(root), "c")["cells"]
    return {"before_keys": before_keys, "after_keys": after_keys,
            "before_cells": before_cells, "after_cells": after_cells,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _unmatched_keeps_stamp(root):
    before_stamp = bb.read_board(str(root))["keys"]["last_tool.file_editor"]
    before_alerts = _canvas_alerts(str(root))
    mark = _events(root)
    ack = bb.canvas_touch(str(root), "src/other.py", tool="file_editor")
    board = bb.read_board(str(root))
    return {"ack": ack, "delta": _events(root) - mark,
            "before_stamp": before_stamp,
            "after_stamp": board["keys"].get("last_tool.file_editor"),
            "before_alerts": before_alerts, "after_alerts": _canvas_alerts(str(root))}


def _direct_stamp_and_blank(root):
    mark = _events(root)
    direct = bb.stamp_tool_event(str(root), "bash", "anything.txt")
    direct_events = _events(root) - mark
    stamp = bb.read_board(str(root))["keys"].get("last_tool.bash")
    mark = _events(root)
    blank = bb.canvas_touch(str(root), "   ")
    blank_events = _events(root) - mark
    return {"direct": direct, "direct_events": direct_events, "stamp": stamp,
            "blank": blank, "blank_events": blank_events}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _no_setup, _touch_no_board,
               lambda r, res: (res["ack"].get("ok") is True
                               and res["ack"].get("touched") == 0
                               and res["ack"].get("canvases") == []
                               and res["delta"] == 0
                               and res["keys"] == [],
                               f"ack={res['ack']} delta={res['delta']} "
                               f"keys={res['keys']!r}")),
        _probe(PROBE_NAMES[1], _active_watch, _touch_unmatched,
               lambda r, res: (res["ack"].get("ok") is True
                               and res["ack"].get("touched") == 0
                               and res["ack"].get("canvases") == []
                               and res["delta"] == 0
                               and res["keys"] == []
                               and res["cells"] == {}
                               and res["alerts"] == [],
                               f"ack={res['ack']} delta={res['delta']} "
                               f"keys={res['keys']!r} cells={len(res['cells'])} "
                               f"alerts={len(res['alerts'])}")),
        _probe(PROBE_NAMES[2], _active_watch, _touch_repeated,
               lambda r, res: (res["a"].get("touched") == 0
                               and res["b"].get("touched") == 0
                               and res["delta"] == 0
                               and res["before_keys"] == res["after_keys"] == []
                               and res["drift"] is True,
                               f"delta={res['delta']} keys={res['after_keys']!r} "
                               f"drift={res['drift']!r}")),
        _probe(PROBE_NAMES[3], _retired_watch, _touch_retired,
               lambda r, res: (res["ack"].get("ok") is True
                               and res["ack"].get("touched") == 0
                               and res["ack"].get("canvases") == []
                               and res["delta"] == 0
                               and res["keys"] == []
                               and res["cells"] == {},
                               f"ack={res['ack']} delta={res['delta']} "
                               f"keys={res['keys']!r} cells={len(res['cells'])}")),
        _probe(PROBE_NAMES[4], _active_watch_sub, _touch_matching,
               lambda r, res: (res["ack"].get("ok") is True
                               and res["ack"].get("touched") == 1
                               and res["ack"].get("canvases") == ["c"]
                               and res["new_events"] == ["tool", "canvas_touch", "alert"]
                               and res["stamp"] is not None
                               and res["stamp"].get("value") == "docs/a.md"
                               and res["stamp"].get("type") == "tool"
                               and res["cell"] is not None
                               and res["cell"].get("kind") == "auto"
                               and res["cell"].get("content") == "dev: a.md"
                               and len(res["alerts"]) == 1,
                               f"ack={res['ack']} events={res['new_events']!r} "
                               f"stamp={res['stamp']!r} cell={res['cell']!r} "
                               f"alerts={len(res['alerts'])}")),
        _probe(PROBE_NAMES[5], _active_watch, _touch_replay,
               lambda r, res: (res["before_keys"] == res["after_keys"]
                               and res["before_cells"] == res["after_cells"]
                               and "last_tool.dev" in res["after_keys"]
                               and "docs/a.md" in res["after_cells"]
                               and res["drift"] is True,
                               f"keys={res['after_keys']!r} "
                               f"cells={len(res['after_cells'])} "
                               f"drift={res['drift']!r}")),
        _probe(PROBE_NAMES[6], _with_prior_stamp, _unmatched_keeps_stamp,
               lambda r, res: (res["ack"].get("touched") == 0
                               and res["delta"] == 0
                               and res["after_stamp"] == res["before_stamp"]
                               and res["after_stamp"].get("value") == "docs/original.md"
                               and res["before_alerts"] == res["after_alerts"] == [],
                               f"delta={res['delta']} "
                               f"stamp={res['after_stamp']!r} "
                               f"alerts={len(res['after_alerts'])}")),
        _probe(PROBE_NAMES[7], _no_setup, _direct_stamp_and_blank,
               lambda r, res: (res["direct"].get("ok") is True
                               and res["direct"].get("touched") == 0
                               and res["direct_events"] == 1
                               and res["stamp"] is not None
                               and res["stamp"].get("value") == "anything.txt"
                               and res["stamp"].get("type") == "tool"
                               and res["blank"].get("ok") is False
                               and "error" in res["blank"]
                               and res["blank_events"] == 0,
                               f"direct_events={res['direct_events']} "
                               f"stamp={res['stamp']!r} blank={res['blank']} "
                               f"blank_events={res['blank_events']}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: unmatched canvas_touch appends its tool event")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_guard = bb._noop_event_guard
    if _BROKEN:
        bb._noop_event_guard = lambda: False
    try:
        results = _probes()
    finally:
        bb._noop_event_guard = original_guard

    if args.samples:
        path = pathlib.Path(args.samples)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for item in results:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    ok = sum(1 for r in results if r["ok"])
    n = len(results)
    for r in results:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"unmatched_canvas_touch_noop_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
