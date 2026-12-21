#!/usr/bin/env python3
"""bench_canvas_grid_dimension_validation — do canvas grids reject bool and float dimensions?

    python3 scripts/bench/bench_canvas_grid_dimension_validation.py --samples docs/experiments/E-427/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_grid_dimension_validation.py --broken   # rule-7 control

Probes:
  1. canvas_create refuses boolean grid dimensions in sequences and strings without creating a canvas or event
  2. canvas_resize refuses boolean grid dimensions and leaves an existing grid, cells and event log unchanged
  3. canvas_create refuses float grid dimensions without truncating them into a new canvas or event
  4. canvas_resize refuses float grid dimensions and leaves an existing grid, cells and event log unchanged
  5. canvas_create and canvas_resize still accept trimmed integer-string and integer sequence grids and clamp bounds
  6. invalid grid dimensions on a retired canvas do not reassert it, append events or change its marker
  7. preserved invariant: omitted grid None still creates a free canvas and retrieving an active canvas stays a no-op
  8. preserved invariant: valid create and resize with cells replay identically across a rebuild with doctor drift in sync

`--broken` restores the pre-fix grid parser that coerces booleans and
fractional floats with int(), accepting invalid dimensions.

The metric is `canvas_grid_dimension_validation_accuracy`.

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

THRESHOLD = "canvas_grid_dimension_validation_accuracy == 1.0"

PROBE_NAMES = (
    "canvas_create refuses boolean grid dimensions in sequences and strings without creating a canvas or event",
    "canvas_resize refuses boolean grid dimensions and leaves an existing grid, cells and event log unchanged",
    "canvas_create refuses float grid dimensions without truncating them into a new canvas or event",
    "canvas_resize refuses float grid dimensions and leaves an existing grid, cells and event log unchanged",
    "canvas_create and canvas_resize still accept trimmed integer-string and integer sequence grids and clamp bounds",
    "invalid grid dimensions on a retired canvas do not reassert it, append events or change its marker",
    "preserved invariant: omitted grid None still creates a free canvas and retrieving an active canvas stays a no-op",
    "preserved invariant: valid create and resize with cells replay identically across a rebuild with doctor drift in sync",
)

_BROKEN = False

_PRODUCT_PARSE = bb._parse_grid


def _legacy_parse_grid(spec):
    if spec is None:
        return None
    if isinstance(spec, str):
        try:
            w, h = spec.lower().split("x", 1)
            grid = [max(1, min(bb.MAX_GRID, int(w))),
                    max(1, min(bb.MAX_GRID, int(h)))]
        except (ValueError, AttributeError):
            return None
    elif isinstance(spec, (list, tuple)) and len(spec) == 2:
        try:
            grid = [max(1, min(bb.MAX_GRID, int(spec[0]))),
                    max(1, min(bb.MAX_GRID, int(spec[1])))]
        except (ValueError, TypeError):
            return None
    else:
        return None
    return grid


def _install_control():
    bb._parse_grid = _legacy_parse_grid if _BROKEN else _PRODUCT_PARSE


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-grid-dimension-"))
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


def _empty(root):
    pass


def _sized_canvas(root):
    bb.canvas_create(str(root), "c", grid="4x4")
    bb.canvas_set(str(root), "c", "A1", "kept", kind="decision")


def _retired_canvas(root):
    _sized_canvas(root)
    bb.retire(str(root), "c", reason="old")


def _a1(root):
    bad = ([True, False], [True, 4], (4, False), ["True", "4"],
           [False, "2"], "Truex4", "4xfalse")
    acks = [bb.canvas_create(str(root), f"b{i}", grid=grid)
            for i, grid in enumerate(bad)]
    return {"acks": acks, "canvases": bb.read_board(str(root))["canvases"],
            "events": _entries(root)}


def _a2(root):
    mark = len(_entries(root))
    bad = ([True, False], [True, 8], ("8", False), [False, "2"],
           "truex8", "8xFalse")
    acks = [bb.canvas_resize(str(root), "c", grid) for grid in bad]
    board = bb.read_board(str(root))
    return {"acks": acks, "grid": board["canvases"]["c"]["grid"],
            "cells": board["canvases"]["c"]["cells"],
            "new_events": _entries(root)[mark:], "mark": mark}


def _a3(root):
    bad = ([4.5, 2], [4, 2.9], (3.0, 4), [0.5, 0.5], ["4.0", "2"],
           "4.5x2")
    acks = [bb.canvas_create(str(root), f"f{i}", grid=grid)
            for i, grid in enumerate(bad)]
    return {"acks": acks, "canvases": bb.read_board(str(root))["canvases"],
            "events": _entries(root)}


def _a4(root):
    mark = len(_entries(root))
    bad = ([7.9, 5], (6, 3.2), [4.0, 4.0], ["6", "3.0"], "6.5x3")
    acks = [bb.canvas_resize(str(root), "c", grid) for grid in bad]
    board = bb.read_board(str(root))
    return {"acks": acks, "grid": board["canvases"]["c"]["grid"],
            "cells": board["canvases"]["c"]["cells"],
            "new_events": _entries(root)[mark:], "mark": mark}


def _a5(root):
    c1 = bb.canvas_create(str(root), "s", grid=("2", " 5 "))
    c2 = bb.canvas_create(str(root), "u", grid=" 8X2 ")
    c3 = bb.canvas_create(str(root), "t", grid=[1, 999])
    c4 = bb.canvas_create(str(root), "z", grid=(" 0 ", "-3"))
    r1 = bb.canvas_resize(str(root), "u", [" 7 ", "3"])
    r2 = bb.canvas_resize(str(root), "s", (" 2 ", 5))
    board = bb.read_board(str(root))
    return {"creates": (c1, c2, c3, c4), "resizes": (r1, r2),
            "grids": {name: cv["grid"]
                      for name, cv in board["canvases"].items()},
            "max": bb.MAX_GRID}


def _a6(root):
    before_marker = bb.retired_map(str(root))["c"]
    mark = len(_entries(root))
    c_ack = bb.canvas_create(str(root), "c", grid=[True, 4])
    r_ack = bb.canvas_resize(str(root), "c", [4.5, 4])
    board = bb.read_board(str(root))
    return {"before": before_marker, "after": bb.retired_map(str(root)).get("c"),
            "c_ack": c_ack, "r_ack": r_ack,
            "grid": board["canvases"]["c"]["grid"],
            "cells": board["canvases"]["c"]["cells"],
            "new_events": _entries(root)[mark:], "mark": mark}


def _a7(root):
    free = bb.canvas_create(str(root), "free")
    sized = bb.canvas_create(str(root), "sized", grid="3x3")
    mark = len(_entries(root))
    again = bb.canvas_create(str(root), "sized", grid="8x8")
    board = bb.read_board(str(root))
    return {"free": free, "sized": sized, "again": again,
            "free_grid": board["canvases"]["free"]["grid"],
            "sized_grid": board["canvases"]["sized"]["grid"],
            "new_events": _entries(root)[mark:], "mark": mark}


def _a8(root):
    created = bb.canvas_create(str(root), "c", grid=[2, "3"], focus=True)
    bb.canvas_set(str(root), "c", "A1", "hello", kind="note")
    resized = bb.canvas_resize(str(root), "c", (" 5 ", 4))
    before = bb.read_board(str(root))
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"created": created, "resized": resized,
            "before_cv": before["canvases"], "after_cv": after["canvases"],
            "before_hot": before["hot_canvas"],
            "after_hot": after["hot_canvas"],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _all_refused(acks, error):
    return all(a == error for a in acks)


def _grid_create_error():
    return {"ok": False, "error": "canvas-create needs a valid --grid WxH"}


def _grid_resize_error():
    return {"ok": False, "error": "canvas-resize needs a valid --grid WxH"}


CHECKS = (
    lambda root, r: (
        _all_refused(r["acks"], _grid_create_error())
        and r["canvases"] == {} and r["events"] == [],
        f"acks={r['acks']} canvases={r['canvases']} events={r['events']}",
    ),
    lambda root, r: (
        _all_refused(r["acks"], _grid_resize_error())
        and r["grid"] == [4, 4]
        and r["cells"].get("A1", {}).get("content") == "kept"
        and r["new_events"] == [],
        f"acks={r['acks']} grid={r['grid']} cells={r['cells']} "
        f"new_events={r['new_events']} mark={r['mark']}",
    ),
    lambda root, r: (
        _all_refused(r["acks"], _grid_create_error())
        and r["canvases"] == {} and r["events"] == [],
        f"acks={r['acks']} canvases={r['canvases']} events={r['events']}",
    ),
    lambda root, r: (
        _all_refused(r["acks"], _grid_resize_error())
        and r["grid"] == [4, 4]
        and r["cells"].get("A1", {}).get("content") == "kept"
        and r["new_events"] == [],
        f"acks={r['acks']} grid={r['grid']} cells={r['cells']} "
        f"new_events={r['new_events']} mark={r['mark']}",
    ),
    lambda root, r: (
        all(a.get("ok") is True for a in r["creates"])
        and all(a.get("ok") is True for a in r["resizes"])
        and r["creates"][0]["grid"] == [2, 5]
        and r["creates"][1]["grid"] == [8, 2]
        and r["creates"][2]["grid"] == [1, r["max"]]
        and r["creates"][3]["grid"] == [1, 1]
        and r["resizes"][0]["grid"] == [7, 3]
        and r["resizes"][1]["grid"] == [2, 5]
        and r["grids"] == {"s": [2, 5], "u": [7, 3],
                           "t": [1, r["max"]], "z": [1, 1]},
        f"creates={r['creates']} resizes={r['resizes']} "
        f"grids={r['grids']} max={r['max']}",
    ),
    lambda root, r: (
        r["c_ack"] == _grid_create_error()
        and r["r_ack"] == _grid_resize_error()
        and r["after"] == r["before"]
        and r["grid"] == [4, 4]
        and r["cells"].get("A1", {}).get("content") == "kept"
        and r["new_events"] == [],
        f"before={r['before']} after={r['after']} c_ack={r['c_ack']} "
        f"r_ack={r['r_ack']} grid={r['grid']} cells={r['cells']} "
        f"new_events={r['new_events']} mark={r['mark']}",
    ),
    lambda root, r: (
        r["free"].get("ok") is True and r["free"].get("grid") is None
        and r["free_grid"] is None
        and r["sized"].get("ok") is True and r["sized"].get("grid") == [3, 3]
        and r["again"].get("ok") is True and r["again"].get("grid") == [3, 3]
        and r["again"].get("existed") is True
        and r["sized_grid"] == [3, 3]
        and r["new_events"] == [],
        f"free={r['free']} sized={r['sized']} again={r['again']} "
        f"free_grid={r['free_grid']} sized_grid={r['sized_grid']} "
        f"new_events={r['new_events']} mark={r['mark']}",
    ),
    lambda root, r: (
        r["created"].get("ok") is True and r["created"].get("grid") == [2, 3]
        and r["created"].get("focused") is True
        and r["resized"].get("ok") is True and r["resized"].get("grid") == [5, 4]
        and r["before_cv"] == r["after_cv"]
        and r["before_cv"]["c"]["grid"] == [5, 4]
        and r["before_cv"]["c"]["cells"]["A1"]["content"] == "hello"
        and r["before_hot"] == r["after_hot"] == "c"
        and r["drift"] is True,
        f"created={r['created']} resized={r['resized']} "
        f"before_cv={r['before_cv']} after_cv={r['after_cv']} "
        f"hot=({r['before_hot']},{r['after_hot']}) drift={r['drift']}",
    ),
)

ACTIONS = (
    (_empty, _a1),
    (_sized_canvas, _a2),
    (_empty, _a3),
    (_sized_canvas, _a4),
    (_empty, _a5),
    (_retired_canvas, _a6),
    (_empty, _a7),
    (_empty, _a8),
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    try:
        records = []
        for name, (setup, action), check in zip(PROBE_NAMES, ACTIONS, CHECKS):
            records.append(_probe(name, setup, action, check))
    finally:
        bb._parse_grid = _PRODUCT_PARSE
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"canvas_grid_dimension_validation_accuracy={passed / total:.2f} "
          f"({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
