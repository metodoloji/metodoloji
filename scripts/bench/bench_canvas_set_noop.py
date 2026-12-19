#!/usr/bin/env python3
"""bench_canvas_set_noop — does a no-op canvas_set refresh updated or route alerts?

    python3 scripts/bench/bench_canvas_set_noop.py --samples docs/experiments/E-375/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_set_noop.py --broken   # rule-7 control

Probes:
  1. no-op canvas_set with identical content, kind and coordinates does not refresh canvas updated
  2. that no-op canvas_set does not refresh the cell updated timestamp
  3. that no-op canvas_set routes no canvas alert
  4. canvas_set on a missing canvas routes no canvas alert
  5. no-op canvas_set on a retired canvas keeps its cells unchanged and does not refresh updated
  6. rebuild from the event log after no-op sets preserves the original updated timestamps
  7. preserved invariant: a real content change refreshes canvas and cell updated and routes one canvas alert
  8. preserved invariant: a real set reasserts a retired canvas and a same-content set with a changed kind or coordinate is a real edit that refreshes updated and routes an alert

`--broken` restores the pre-fix canvas_cell fold (always overwrite, reassert and
refresh updated) and the always-routing canvas_set alert, while the E-371 fold
guards stay.

The metric is `canvas_set_noop_accuracy`.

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
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_canvas as canvas  # noqa: E402

THRESHOLD = "canvas_set_noop_accuracy == 1.0"

PROBE_NAMES = (
    "no-op canvas_set with identical content, kind and coordinates does not refresh canvas updated",
    "that no-op canvas_set does not refresh the cell updated timestamp",
    "that no-op canvas_set routes no canvas alert",
    "canvas_set on a missing canvas routes no canvas alert",
    "no-op canvas_set on a retired canvas keeps its cells unchanged and does not refresh updated",
    "rebuild from the event log after no-op sets preserves the original updated timestamps",
    "preserved invariant: a real content change refreshes canvas and cell updated and routes one canvas alert",
    "preserved invariant: a real set reasserts a retired canvas and a same-content set with a changed kind or coordinate is a real edit that refreshes updated and routes an alert",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-set-noop-"))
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


def _active_with_cell(root):
    bb.canvas_create(str(root), "a", grid="8x8")
    bb.canvas_set(str(root), "a", "A1", "x")
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")


def _retired_with_cell(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.canvas_set(str(root), "m", "A1", "x")
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")
    bb.retire(str(root), "m", reason="old")


def _missing(root):
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")


def _canvas_updated(root, name="a"):
    return bb.read_board(str(root))["canvases"][name]["updated"]


def _cell_updated(root, name="a", cell="A1"):
    return bb.read_board(str(root))["canvases"][name]["cells"][cell]["updated"]


def _canvas_alerts(root):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == "notes" and a.get("kind") == "canvas"]


def _noop_set(root):
    time.sleep(0.01)
    before = (_canvas_updated(root), _cell_updated(root))
    bb.canvas_set(str(root), "a", "A1", "x", kind="note", x=None, y=None)
    return before


def _noop_set_then_rebuild(root):
    t = _noop_set(root)
    bb.canvas_set(str(root), "a", "A1", "x", kind="note", x=None, y=None)
    bb.rebuild(str(root))
    return t


def _retired_noop_set(root):
    time.sleep(0.01)
    t = _canvas_updated(root, "m")
    cells = dict(bb.read_board(str(root))["canvases"]["m"]["cells"])
    bb.canvas_set(str(root), "m", "A1", "x")
    return (t, cells)


def _real_content_change(root):
    time.sleep(0.01)
    t0 = (_canvas_updated(root), _cell_updated(root))
    bb.canvas_set(str(root), "a", "A1", "y")
    t1 = (_canvas_updated(root), _cell_updated(root))
    return (t0, t1)


def _kind_and_coord_change(root):
    time.sleep(0.01)
    t0 = _canvas_updated(root, "m")
    bb.canvas_set(str(root), "m", "A1", "x", kind="decision")
    t1 = _canvas_updated(root, "m")
    bb.canvas_set(str(root), "m", "A1", "x", kind="decision", x=2, y=3)
    t2 = _canvas_updated(root, "m")
    return (t0, t1, t2)


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _active_with_cell, _noop_set,
               lambda r, before: (_canvas_updated(r) == before[0],
                                  f"canvas updated {'changed' if _canvas_updated(r) != before[0] else 'kept'}")),
        _probe(PROBE_NAMES[1], _active_with_cell, _noop_set,
               lambda r, before: (_cell_updated(r) == before[1],
                                  f"cell updated {'changed' if _cell_updated(r) != before[1] else 'kept'}")),
        _probe(PROBE_NAMES[2], _active_with_cell, lambda r: bb.canvas_set(str(r), "a", "A1", "x"),
               lambda r, _res: (_canvas_alerts(r) == [],
                                f"canvas alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[3], _missing, lambda r: bb.canvas_set(str(r), "ghost", "A1", "x"),
               lambda r, _res: (_canvas_alerts(r) == [],
                                f"canvas alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[4], _retired_with_cell, _retired_noop_set,
               lambda r, res: ("m" in bb.retired_map(str(r))
                               and _canvas_updated(r, "m") == res[0]
                               and bb.read_board(str(r))["canvases"]["m"]["cells"] == res[1],
                               f"retired={'m' in bb.retired_map(str(r))} "
                               f"updated {'changed' if _canvas_updated(r, 'm') != res[0] else 'kept'}")),
        _probe(PROBE_NAMES[5], _active_with_cell, _noop_set_then_rebuild,
               lambda r, before: (_canvas_updated(r) == before[0]
                                  and _cell_updated(r) == before[1],
                                  f"rebuilt canvas {'changed' if _canvas_updated(r) != before[0] else 'kept'} "
                                  f"cell {'changed' if _cell_updated(r) != before[1] else 'kept'}")),
        _probe(PROBE_NAMES[6], _active_with_cell, _real_content_change,
               lambda r, res: (res[1][0] > res[0][0] and res[1][1] > res[0][1]
                               and len(_canvas_alerts(r)) == 1,
                               f"timestamps advanced, alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[7], _retired_with_cell, _kind_and_coord_change,
               lambda r, res: ("m" not in bb.retired_map(str(r))
                               and res[1] > res[0] and res[2] > res[1]
                               and bb.read_board(str(r))["canvases"]["m"]["cells"]["A1"]["x"] == 2
                               and len(_canvas_alerts(r)) >= 1,
                               f"reasserted={'m' not in bb.retired_map(str(r))} "
                               f"advanced={res[1] > res[0] and res[2] > res[1]} "
                               f"x={bb.read_board(str(r))['canvases']['m']['cells']['A1']['x']} "
                               f"alerts={len(_canvas_alerts(r))}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: no-op sets refresh updated and alert")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_apply = bb._apply_event
    original_set = canvas.canvas_set
    if _BROKEN:
        def _pre_fix_apply(board, ev):
            if ev.get("event") == "canvas_cell":
                name = str(ev.get("name", ""))[:bb.MAX_CANVAS_NAME]
                cv = board["canvases"].get(name)
                if cv is not None:
                    cell = str(ev.get("cell", ""))[:bb.MAX_CELL_ID]
                    if cell:
                        board["retired"].pop(name, None)
                        cv["cells"][cell] = {
                            "content": str(ev.get("content", ""))[:bb.MAX_CELL_LEN],
                            "kind": str(ev.get("kind", "note"))[:20],
                            "x": ev.get("x"), "y": ev.get("y"),
                            "updated": ev.get("ts", 0.0),
                        }
                        cv["updated"] = ev.get("ts", 0.0)
                return
            original_apply(board, ev)

        def _pre_fix_set(project_root, name, cell, content, *,
                         kind="note", x=None, y=None):
            ack = original_set(project_root, name, cell, content,
                               kind=kind, x=x, y=y)
            text = (f"canvas '{str(name).strip()[:bb.MAX_CANVAS_NAME]}' "
                    f"cell '{str(cell).strip()[:bb.MAX_CELL_ID]}' set "
                    f"({str(kind).strip()[:20] or 'note'})")
            board = bb.read_board(str(project_root))
            if not any(a.get("channel") == "notes" and a.get("text") == text
                       for a in board["alerts"]):
                def _route(b):
                    bb._route_alerts(
                        bb.board_paths(str(project_root)), b,
                        f"canvas:{str(name).strip()[:bb.MAX_CANVAS_NAME]}",
                        "canvas", text)
                    return b, ack
                bb._mutate(str(project_root), _route)
            return ack

        bb._apply_event = _pre_fix_apply
        canvas.canvas_set = _pre_fix_set
    try:
        results = _probes()
    finally:
        bb._apply_event = original_apply
        canvas.canvas_set = original_set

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
    print(f"canvas_set_noop_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
