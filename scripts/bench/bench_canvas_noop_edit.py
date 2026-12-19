#!/usr/bin/env python3
"""bench_canvas_noop_edit — do no-op canvas edits refresh updated or route alerts?

    python3 scripts/bench/bench_canvas_noop_edit.py --samples docs/experiments/E-371/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_noop_edit.py --broken   # rule-7 control

Probes:
  1. no-op canvas_remove on an active canvas does not refresh canvas updated
  2. no-op canvas_remove on an active canvas routes no canvas alert
  3. no-op canvas_clear on an empty active canvas does not refresh updated
  4. no-op canvas_resize to the same grid does not refresh updated
  5. rebuild from the event log after no-op edits preserves the original updated timestamps
  6. preserved invariant: real canvas_remove, move, resize and clear on an active canvas refresh updated and keep their changes
  7. preserved invariant: real canvas_remove on an active canvas still routes one canvas alert
  8. preserved invariant: no-op canvas_remove on a retired canvas still leaves it retired and routes no alert

`--broken` restores the pre-fix fold (no-op edits refresh updated) and routes
the active-canvas no-op remove alert, while the E-368 retired guard stays.

The metric is `canvas_noop_edit_accuracy`.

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

THRESHOLD = "canvas_noop_edit_accuracy == 1.0"

PROBE_NAMES = (
    "no-op canvas_remove on an active canvas does not refresh canvas updated",
    "no-op canvas_remove on an active canvas routes no canvas alert",
    "no-op canvas_clear on an empty active canvas does not refresh updated",
    "no-op canvas_resize to the same grid does not refresh updated",
    "rebuild from the event log after no-op edits preserves the original updated timestamps",
    "preserved invariant: real canvas_remove, move, resize and clear on an active canvas refresh updated and keep their changes",
    "preserved invariant: real canvas_remove on an active canvas still routes one canvas alert",
    "preserved invariant: no-op canvas_remove on a retired canvas still leaves it retired and routes no alert",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-noop-edit-"))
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


def _active_empty(root):
    bb.canvas_create(str(root), "a", grid="8x8")
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")


def _retired_empty(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")
    bb.retire(str(root), "m", reason="old")


def _updated(root, name):
    return bb.read_board(str(root))["canvases"][name]["updated"]


def _canvas_alerts(root):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == "notes" and a.get("kind") == "canvas"]


def _noop_remove(root):
    time.sleep(0.01)
    before = _updated(root, "a")
    bb.canvas_remove(str(root), "a", "ZZ")
    return before


def _noop_clear(root):
    time.sleep(0.01)
    before = _updated(root, "a")
    bb.canvas_clear(str(root), "a")
    return before


def _noop_resize(root):
    time.sleep(0.01)
    before = _updated(root, "a")
    bb.canvas_resize(str(root), "a", "8x8")
    return before


def _noop_edits_then_rebuild(root):
    time.sleep(0.01)
    before = _updated(root, "a")
    bb.canvas_remove(str(root), "a", "ZZ")
    bb.canvas_clear(str(root), "a")
    bb.canvas_resize(str(root), "a", "8x8")
    bb.rebuild(str(root))
    return before


def _real_edits(root):
    time.sleep(0.01)
    before = _updated(root, "a")
    bb.canvas_move(str(root), "a", "A1", "B2")
    moved = _updated(root, "a")
    time.sleep(0.01)
    bb.canvas_resize(str(root), "a", "10x10")
    resized = _updated(root, "a")
    time.sleep(0.01)
    bb.canvas_remove(str(root), "a", "B2")
    removed = _updated(root, "a")
    cells_after_remove = bb.read_canvas(str(root), "a")["cells"]
    bb.canvas_set(str(root), "a", "C3", "y")
    time.sleep(0.01)
    bb.canvas_clear(str(root), "a")
    return (before, moved, resized, removed, cells_after_remove,
            bb.read_canvas(str(root), "a")["cells"])


def _retired_noop(root):
    bb.canvas_remove(str(root), "m", "ZZ")


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _active_with_cell, _noop_remove,
               lambda r, before: (_updated(r, "a") == before,
                                  f"updated {'changed' if _updated(r, 'a') != before else 'kept'}")),
        _probe(PROBE_NAMES[1], _active_with_cell, _noop_remove,
               lambda r, _res: (_canvas_alerts(r) == [],
                                f"canvas alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[2], _active_empty, _noop_clear,
               lambda r, before: (_updated(r, "a") == before,
                                  f"updated {'changed' if _updated(r, 'a') != before else 'kept'}")),
        _probe(PROBE_NAMES[3], _active_empty, _noop_resize,
               lambda r, before: (_updated(r, "a") == before,
                                  f"updated {'changed' if _updated(r, 'a') != before else 'kept'}")),
        _probe(PROBE_NAMES[4], _active_empty, _noop_edits_then_rebuild,
               lambda r, before: (_updated(r, "a") == before,
                                  f"rebuilt updated {'changed' if _updated(r, 'a') != before else 'kept'}")),
        _probe(PROBE_NAMES[5], _active_with_cell, _real_edits,
               lambda r, res: (res[1] > res[0] and res[2] > res[1]
                               and res[3] > res[2]
                               and res[4] == {}
                               and res[5] == {},
                               f"timestamps advanced, cells {res[4]} -> {res[5]}")),
        _probe(PROBE_NAMES[6], _active_with_cell,
               lambda r: bb.canvas_remove(str(r), "a", "A1"),
               lambda r, _res: (len(_canvas_alerts(r)) == 1,
                                f"canvas alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[7], _retired_empty, _retired_noop,
               lambda r, _res: ("m" in bb.retired_map(str(r))
                                and _canvas_alerts(r) == [],
                                f"retired={'m' in bb.retired_map(str(r))} alerts={len(_canvas_alerts(r))}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: no-op edits refresh updated and alert")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_apply = bb._apply_event
    original_remove = canvas.canvas_remove
    if _BROKEN:
        def _pre_fix_apply(board, ev):
            original_apply(board, ev)
            kind = ev.get("event")
            if kind in ("canvas_remove", "canvas_clear", "canvas_resize"):
                cv = board.get("canvases", {}).get(
                    str(ev.get("name", ""))[:bb.MAX_CANVAS_NAME])
                if cv is not None:
                    cv["updated"] = ev.get("ts", 0.0)

        def _pre_fix_remove(project_root, name, cell):
            board = bb.read_board(str(project_root))
            cv = board["canvases"].get(str(name).strip()[:bb.MAX_CANVAS_NAME])
            had_cell = isinstance(cv, dict) and str(cell).strip()[:bb.MAX_CELL_ID] in cv.get("cells", {})
            retired = bb._retired_node(board, f"canvas:{str(name).strip()[:bb.MAX_CANVAS_NAME]}")
            ack = original_remove(project_root, name, cell)
            if not had_cell and not retired:
                def _route(board):
                    paths = bb.board_paths(str(project_root))
                    bb._route_alerts(
                        paths, board,
                        f"canvas:{str(name).strip()[:bb.MAX_CANVAS_NAME]}",
                        "canvas",
                        f"canvas '{str(name).strip()[:bb.MAX_CANVAS_NAME]}' "
                        f"cell '{str(cell).strip()[:bb.MAX_CELL_ID]}' removed")
                    return board, ack
                bb._mutate(str(project_root), _route)
            return ack

        bb._apply_event = _pre_fix_apply
        canvas.canvas_remove = _pre_fix_remove
    try:
        results = _probes()
    finally:
        bb._apply_event = original_apply
        canvas.canvas_remove = original_remove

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
    print(f"canvas_noop_edit_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
