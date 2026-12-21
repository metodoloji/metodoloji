#!/usr/bin/env python3
"""bench_canvas_create_grid_ack — does canvas create report the stored grid?

    python3 scripts/bench/bench_canvas_create_grid_ack.py --samples docs/experiments/E-414/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_create_grid_ack.py --broken   # rule-7 control

Probes:
  1. create on an existing sized canvas with a different grid returns existed true, ack grid equal to the stored grid, board grid unchanged and no event
  2. create on an existing sized canvas with a same grid returns the stored grid and no event
  3. create on an existing sized canvas with grid None reports the stored grid rather than null
  4. create on an existing sized canvas with focus true appends one event whose grid is the stored grid, returns the stored grid, keeps the stored grid and focuses the canvas
  5. create on an existing canvas with padded name and padded grid resolves the stored grid under the trimmed name and appends no event
  6. create on a retired existing canvas reasserts it with an event whose grid and ack grid are the stored grid, keeping the stored grid
  7. creating a new canvas with a grid stores and reports the requested grid, and a new free canvas stores and reports null
  8. preserved invariant: retrieving an active canvas without focus stays a no-op success, cells and stored grid survive a snapshot rebuild with doctor drift in sync, and a real new canvas still appends one create event and appears on the board

`--broken` restores the pre-fix requested-grid echo, so an existing canvas
keeps its stored grid while the ack and event claim the requested grid.

The metric is `canvas_create_grid_ack_accuracy`.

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
from modules import blackboard_canvas as cv  # noqa: E402

THRESHOLD = "canvas_create_grid_ack_accuracy == 1.0"

PROBE_NAMES = (
    "create on an existing sized canvas with a different grid returns existed true, ack grid equal to the stored grid, board grid unchanged and no event",
    "create on an existing sized canvas with a same grid returns the stored grid and no event",
    "create on an existing sized canvas with grid None reports the stored grid rather than null",
    "create on an existing sized canvas with focus true appends one event whose grid is the stored grid, returns the stored grid, keeps the stored grid and focuses the canvas",
    "create on an existing canvas with padded name and padded grid resolves the stored grid under the trimmed name and appends no event",
    "create on a retired existing canvas reasserts it with an event whose grid and ack grid are the stored grid, keeping the stored grid",
    "creating a new canvas with a grid stores and reports the requested grid, and a new free canvas stores and reports null",
    "preserved invariant: retrieving an active canvas without focus stays a no-op success, cells and stored grid survive a snapshot rebuild with doctor drift in sync, and a real new canvas still appends one create event and appears on the board",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        cv._resolved_create_grid = lambda existing_cv, requested: requested


def _create_events(root) -> list[dict]:
    return [e for e in bb.event_entries(bb.board_paths(str(root)))
            if e.get("event") == "canvas_create"]


def _sized(root):
    bb.canvas_create(str(root), "c", grid="4x4")


def _retired(root):
    _sized(root)
    bb.retire(str(root), "c", reason="old")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-create-grid-"))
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


def _a1(root):
    before = len(_create_events(root))
    ack = bb.canvas_create(str(root), "c", grid="8x8")
    return {"ack": ack, "grid": bb.read_board(str(root))["canvases"]["c"]["grid"],
            "events": _create_events(root)[before:]}


def _a2(root):
    before = len(_create_events(root))
    ack = bb.canvas_create(str(root), "c", grid="4x4")
    return {"ack": ack, "grid": bb.read_board(str(root))["canvases"]["c"]["grid"],
            "events": _create_events(root)[before:]}


def _a3(root):
    before = len(_create_events(root))
    ack = bb.canvas_create(str(root), "c", grid=None)
    return {"ack": ack, "grid": bb.read_board(str(root))["canvases"]["c"]["grid"],
            "events": _create_events(root)[before:]}


def _a4(root):
    before = len(_create_events(root))
    ack = bb.canvas_create(str(root), "c", grid="8x8", focus=True)
    board = bb.read_board(str(root))
    return {"ack": ack, "grid": board["canvases"]["c"]["grid"],
            "hot_canvas": board["hot_canvas"], "events": _create_events(root)[before:]}


def _a5(root):
    before = len(_create_events(root))
    ack = bb.canvas_create(str(root), "  c  ", grid=" 8x8 ")
    return {"ack": ack, "grid": bb.read_board(str(root))["canvases"]["c"]["grid"],
            "events": _create_events(root)[before:]}


def _a6(root):
    before = len(_create_events(root))
    ack = bb.canvas_create(str(root), "c", grid="8x8")
    board = bb.read_board(str(root))
    return {"ack": ack, "grid": board["canvases"]["c"]["grid"],
            "retired": board.get("retired", {}), "events": _create_events(root)[before:]}


def _a7(root):
    sized = bb.canvas_create(str(root), "s", grid="6x2")
    free = bb.canvas_create(str(root), "f")
    board = bb.read_board(str(root))
    return {"sized": sized, "free": free,
            "sized_grid": board["canvases"]["s"]["grid"],
            "free_grid": board["canvases"]["f"]["grid"],
            "events": _create_events(root)}


def _a8(root):
    bb.canvas_set(str(root), "c", "A1", "core", kind="decision")
    again = bb.canvas_create(str(root), "c")
    fresh = bb.canvas_create(str(root), "new", grid="3x3")
    before = bb.read_board(str(root))
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"again": again, "fresh": fresh, "before": before,
            "after": after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "grid": [4, 4],
                     "existed": True, "focused": False}
        and r["grid"] == [4, 4] and r["events"] == [],
        f"ack={r['ack']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "grid": [4, 4],
                     "existed": True, "focused": False}
        and r["grid"] == [4, 4] and r["events"] == [],
        f"ack={r['ack']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "grid": [4, 4],
                     "existed": True, "focused": False}
        and r["grid"] == [4, 4] and r["events"] == [],
        f"ack={r['ack']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "grid": [4, 4],
                     "existed": True, "focused": True}
        and r["grid"] == [4, 4] and r["hot_canvas"] == "c"
        and len(r["events"]) == 1
        and r["events"][0]["grid"] == [4, 4],
        f"ack={r['ack']} grid={r['grid']} hot_canvas={r['hot_canvas']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "grid": [4, 4],
                     "existed": True, "focused": False}
        and r["grid"] == [4, 4] and r["events"] == [],
        f"ack={r['ack']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "grid": [4, 4],
                     "existed": True, "focused": False}
        and r["grid"] == [4, 4] and r["retired"] == {}
        and len(r["events"]) == 1
        and r["events"][0]["grid"] == [4, 4],
        f"ack={r['ack']} grid={r['grid']} retired={r['retired']} events={r['events']}",
    ),
    lambda root, r: (
        r["sized"] == {"ok": True, "canvas": "s", "grid": [6, 2],
                       "existed": False, "focused": False}
        and r["free"] == {"ok": True, "canvas": "f", "grid": None,
                          "existed": False, "focused": False}
        and r["sized_grid"] == [6, 2] and r["free_grid"] is None
        and [e["grid"] for e in r["events"]] == [[6, 2], None],
        f"sized={r['sized']} free={r['free']} sized_grid={r['sized_grid']} free_grid={r['free_grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["again"] == {"ok": True, "canvas": "c", "grid": [4, 4],
                       "existed": True, "focused": False}
        and r["fresh"] == {"ok": True, "canvas": "new", "grid": [3, 3],
                           "existed": False, "focused": False}
        and r["before"]["canvases"]["c"]["cells"]["A1"]["content"] == "core"
        and r["before"]["canvases"]["c"]["cells"]["A1"]["kind"] == "decision"
        and r["before"]["canvases"]["c"]["grid"] == [4, 4]
        and r["before"]["canvases"]["new"]["grid"] == [3, 3]
        and r["after"]["canvases"] == r["before"]["canvases"]
        and len([e for e in r["after"].get("alerts", [])]) == 0
        and r["drift"] is True,
        f"again={r['again']} fresh={r['fresh']} before={r['before']} after={r['after']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_sized, _a1),
    (_sized, _a2),
    (_sized, _a3),
    (_sized, _a4),
    (_sized, _a5),
    (_retired, _a6),
    (lambda r: None, _a7),
    (_sized, _a8),
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    records = []
    for name, (setup, action), check in zip(PROBE_NAMES, ACTIONS, CHECKS):
        records.append(_probe(name, setup, action, check))
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"canvas_create_grid_ack_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
