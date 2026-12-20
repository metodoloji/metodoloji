#!/usr/bin/env python3
"""bench_canvas_self_move_reposition — does a self-move with new coordinates reposition the cell?

    python3 scripts/bench/bench_canvas_self_move_reposition.py --samples docs/experiments/E-393/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_self_move_reposition.py --broken   # rule-7 control

Probes:
  1. moving a cell to itself with new x and y returns ok true with moved true, appends one canvas_move event and updates both coordinates while keeping the cell id, content and kind
  2. a same-cell move carrying only a new x updates x and preserves y, content and kind
  3. a same-cell reposition refreshes the cell and canvas updated timestamps without touching sibling cells
  4. rebuilding from the event log after a same-cell reposition reproduces the coordinates and timestamps with the same event count and doctor drift in sync
  5. preserved invariant: a self-move with no coordinates or unchanged coordinates appends no event, reports moved false and leaves updated unchanged
  6. preserved invariant: moving a cell to a new id, with and without new coordinates, moves its content, updates destination coordinates when given, removes the source cell and appends one event
  7. preserved invariant: moving from a missing cell with coordinates reports moved false and appends no event
  8. preserved invariant: a same-cell reposition on a retired canvas clears the retirement marker and survives replay

`--broken` restores the pre-fix self-move drop so a same-cell move with new
coordinates is ignored, and disables the no-op guard so unchanged self-moves
append events.

The metric is `canvas_self_move_reposition_accuracy`.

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

THRESHOLD = "canvas_self_move_reposition_accuracy == 1.0"

PROBE_NAMES = (
    "moving a cell to itself with new x and y returns ok true with moved true, appends one canvas_move event and updates both coordinates while keeping the cell id, content and kind",
    "a same-cell move carrying only a new x updates x and preserves y, content and kind",
    "a same-cell reposition refreshes the cell and canvas updated timestamps without touching sibling cells",
    "rebuilding from the event log after a same-cell reposition reproduces the coordinates and timestamps with the same event count and doctor drift in sync",
    "preserved invariant: a self-move with no coordinates or unchanged coordinates appends no event, reports moved false and leaves updated unchanged",
    "preserved invariant: moving a cell to a new id, with and without new coordinates, moves its content, updates destination coordinates when given, removes the source cell and appends one event",
    "preserved invariant: moving from a missing cell with coordinates reports moved false and appends no event",
    "preserved invariant: a same-cell reposition on a retired canvas clears the retirement marker and survives replay",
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
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-self-move-reposition-"))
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


def _positioned(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_set(str(root), "c", "A", "alpha", x=1, y=2)
    bb.canvas_set(str(root), "c", "S", "sibling", x=5, y=6)


def _retired_positioned(root):
    _positioned(root)
    bb.retire(str(root), "c", reason="done")


def _cells(root, name="c"):
    return bb.read_canvas(str(root), name)["cells"]


def _canvas_row(root, name="c"):
    return bb.read_board(str(root))["canvases"][name]


def _self_xy(root):
    mark = len(_entries(root))
    ack = bb.canvas_move(str(root), "c", "A", "A", x=10, y=20)
    new = _entries(root)[mark:]
    return {"ack": ack, "new": new, "cells": _cells(root)}


def _self_x_only(root):
    mark = _events(root)
    ack = bb.canvas_move(str(root), "c", "A", "A", x=10)
    return {"ack": ack, "delta": _events(root) - mark, "cells": _cells(root)}


def _self_timestamps(root):
    before_cell = dict(_cells(root)["A"])
    before_canvas = _canvas_row(root)["updated"]
    before_sibling = dict(_cells(root)["S"])
    ack = bb.canvas_move(str(root), "c", "A", "A", x=10, y=20)
    after_cell = dict(_cells(root)["A"])
    after_canvas = _canvas_row(root)["updated"]
    return {"ack": ack, "before_cell": before_cell,
            "after_cell": after_cell, "before_canvas": before_canvas,
            "after_canvas": after_canvas,
            "before_sibling": before_sibling,
            "after_sibling": dict(_cells(root)["S"])}


def _self_replay(root):
    bb.canvas_move(str(root), "c", "A", "A", x=10, y=20)
    before_cells = _cells(root)
    before_canvas = _canvas_row(root)
    before_events = _events(root)
    snap = pathlib.Path(bb.board_paths(str(root))["snapshot"])
    if snap.exists():
        snap.unlink()
    bb.rebuild(str(root))
    return {"before_cells": before_cells, "after_cells": _cells(root),
            "before_canvas": before_canvas,
            "after_canvas": _canvas_row(root),
            "before_events": before_events, "after_events": _events(root),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _self_noop(root):
    before_cell = dict(_cells(root)["A"])
    before_canvas = _canvas_row(root)["updated"]
    mark = _events(root)
    a = bb.canvas_move(str(root), "c", "A", "A")
    b = bb.canvas_move(str(root), "c", "A", "A", x=1, y=2)
    return {"a": a, "b": b, "delta": _events(root) - mark,
            "before_cell": before_cell, "after_cell": dict(_cells(root)["A"]),
            "before_canvas": before_canvas,
            "after_canvas": _canvas_row(root)["updated"]}


def _rename_moves(root):
    mark = len(_entries(root))
    a = bb.canvas_move(str(root), "c", "A", "B", x=7, y=8)
    new_a = _entries(root)[mark:]
    cells_a = _cells(root)
    mark = _events(root)
    b = bb.canvas_move(str(root), "c", "B", "D")
    return {"a": a, "new_a": new_a, "cells_a": cells_a,
            "b": b, "delta_b": _events(root) - mark,
            "cells_b": _cells(root)}


def _missing_source(root):
    before = _cells(root)
    mark = _events(root)
    ack = bb.canvas_move(str(root), "c", "zz", "B", x=9, y=9)
    return {"ack": ack, "delta": _events(root) - mark,
            "before": before, "after": _cells(root)}


def _retired_reposition(root):
    ack = bb.canvas_move(str(root), "c", "A", "A", x=10, y=20)
    marker_after = bb.retired_map(str(root)).get("c")
    before_cells = _cells(root)
    bb.rebuild(str(root))
    return {"ack": ack, "marker_after": marker_after,
            "before_cells": before_cells, "after_cells": _cells(root),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _positioned, _self_xy,
               lambda r, res: (res["ack"].get("ok") is True
                               and res["ack"].get("moved") is True
                               and len(res["new"]) == 1
                               and res["new"][0].get("event") == "canvas_move"
                               and res["new"][0].get("to") == "A"
                               and res["new"][0].get("x") == 10
                               and res["new"][0].get("y") == 20
                               and list(res["cells"]) == ["A", "S"]
                               and res["cells"]["A"].get("content") == "alpha"
                               and res["cells"]["A"].get("kind") == "note"
                               and res["cells"]["A"].get("x") == 10
                               and res["cells"]["A"].get("y") == 20,
                               f"ack={res['ack']} new={res['new']!r} "
                               f"cell={res['cells'].get('A')!r}")),
        _probe(PROBE_NAMES[1], _positioned, _self_x_only,
               lambda r, res: (res["ack"].get("moved") is True
                               and res["delta"] == 1
                               and res["cells"]["A"].get("x") == 10
                               and res["cells"]["A"].get("y") == 2
                               and res["cells"]["A"].get("content") == "alpha"
                               and res["cells"]["A"].get("kind") == "note",
                               f"ack={res['ack']} delta={res['delta']} "
                               f"cell={res['cells'].get('A')!r}")),
        _probe(PROBE_NAMES[2], _positioned, _self_timestamps,
               lambda r, res: (res["ack"].get("moved") is True
                               and res["after_cell"].get("updated")
                               > res["before_cell"].get("updated", 0.0)
                               and res["after_canvas"]
                               > res["before_canvas"]
                               and res["after_sibling"] == res["before_sibling"],
                               f"cell_ts={res['before_cell'].get('updated')}->"
                               f"{res['after_cell'].get('updated')} "
                               f"canvas_ts={res['before_canvas']}->"
                               f"{res['after_canvas']} "
                               f"sibling_changed="
                               f"{res['after_sibling'] != res['before_sibling']}")),
        _probe(PROBE_NAMES[3], _positioned, _self_replay,
               lambda r, res: (res["before_cells"] == res["after_cells"]
                               and res["before_canvas"] == res["after_canvas"]
                               and res["before_events"] == res["after_events"]
                               and res["after_cells"]["A"].get("x") == 10
                               and res["after_cells"]["A"].get("y") == 20
                               and res["drift"] is True,
                               f"cells={res['after_cells'].get('A')!r} "
                               f"events={res['before_events']}/"
                               f"{res['after_events']} drift={res['drift']!r}")),
        _probe(PROBE_NAMES[4], _positioned, _self_noop,
               lambda r, res: (res["a"].get("moved") is False
                               and res["b"].get("moved") is False
                               and res["delta"] == 0
                               and res["after_cell"] == res["before_cell"]
                               and res["after_canvas"] == res["before_canvas"],
                               f"a={res['a']} b={res['b']} delta={res['delta']} "
                               f"cell_same={res['after_cell'] == res['before_cell']}")),
        _probe(PROBE_NAMES[5], _positioned, _rename_moves,
               lambda r, res: (res["a"].get("ok") is True
                               and res["a"].get("moved") is True
                               and len(res["new_a"]) == 1
                               and "A" not in res["cells_a"]
                               and "B" in res["cells_a"]
                               and res["cells_a"]["B"].get("content") == "alpha"
                               and res["cells_a"]["B"].get("x") == 7
                               and res["cells_a"]["B"].get("y") == 8
                               and res["b"].get("moved") is True
                               and res["delta_b"] == 1
                               and "B" not in res["cells_b"]
                               and res["cells_b"]["D"].get("x") == 7
                               and res["cells_b"]["D"].get("y") == 8,
                               f"a={res['a']} cells_a={res['cells_a']!r} "
                               f"cells_b={res['cells_b']!r}")),
        _probe(PROBE_NAMES[6], _positioned, _missing_source,
               lambda r, res: (res["ack"].get("ok") is True
                               and res["ack"].get("moved") is False
                               and res["delta"] == 0
                               and res["before"] == res["after"]
                               and "B" not in res["after"],
                               f"ack={res['ack']} delta={res['delta']} "
                               f"cells={list(res['after'])!r}")),
        _probe(PROBE_NAMES[7], _retired_positioned, _retired_reposition,
               lambda r, res: (res["ack"].get("moved") is True
                               and res["marker_after"] is None
                               and res["before_cells"] == res["after_cells"]
                               and res["after_cells"]["A"].get("x") == 10
                               and res["after_cells"]["A"].get("y") == 20
                               and res["drift"] is True,
                               f"ack={res['ack']} marker={res['marker_after']!r} "
                               f"cell={res['after_cells'].get('A')!r} "
                               f"drift={res['drift']!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: same-cell moves ignore coordinates and no-op self-moves append")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_guard = bb._noop_event_guard
    original_apply = bb._apply_event
    if _BROKEN:
        bb._noop_event_guard = lambda: False

        def _pre_fix_apply(board, ev):
            if ev.get("event") == "canvas_move" and ev.get("cell") == ev.get("to"):
                return
            return original_apply(board, ev)

        bb._apply_event = _pre_fix_apply
    try:
        results = _probes()
    finally:
        bb._noop_event_guard = original_guard
        bb._apply_event = original_apply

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
    print(f"canvas_self_move_reposition_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
