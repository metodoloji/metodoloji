#!/usr/bin/env python3
"""bench_canvas_resize_grid_validation — does canvas resize refuse a bad grid?

    python3 scripts/bench/bench_canvas_resize_grid_validation.py --samples docs/experiments/E-413/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_resize_grid_validation.py --broken   # rule-7 control

Probes:
  1. resize with an invalid grid string is refused with an error, leaves the canvas grid unchanged and appends no event
  2. resize with a None grid is refused and leaves the grid unchanged with no event
  3. resize with an empty or whitespace-only grid is refused and leaves the grid unchanged with no event
  4. resize with a padded lowercase or uppercase WxH string stores the parsed grid and appends one event
  5. resize with a two-element list grid stores the parsed grid
  6. resize clamps extreme and zero grids to the documented bounds
  7. resize to the same grid and resize of a missing canvas remain no-op successes that report the requested grid without appending an event
  8. preserved invariant: valid resize preserves cells, rebuilds identically from the event log with doctor drift in sync, retains the grid on replay, and canvas_create without a grid still creates a free canvas

`--broken` restores the pre-fix resize that coerced an unparsable grid to
None, freeing the canvas instead of refusing.

The metric is `canvas_resize_grid_validation_accuracy`.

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

THRESHOLD = "canvas_resize_grid_validation_accuracy == 1.0"

PROBE_NAMES = (
    "resize with an invalid grid string is refused with an error, leaves the canvas grid unchanged and appends no event",
    "resize with a None grid is refused and leaves the grid unchanged with no event",
    "resize with an empty or whitespace-only grid is refused and leaves the grid unchanged with no event",
    "resize with a padded lowercase or uppercase WxH string stores the parsed grid and appends one event",
    "resize with a two-element list grid stores the parsed grid",
    "resize clamps extreme and zero grids to the documented bounds",
    "resize to the same grid and resize of a missing canvas remain no-op successes that report the requested grid without appending an event",
    "preserved invariant: valid resize preserves cells, rebuilds identically from the event log with doctor drift in sync, retains the grid on replay, and canvas_create without a grid still creates a free canvas",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        cv._valid_resize_grid = lambda parsed: True


def _events(root) -> list[dict]:
    return [e for e in bb.event_entries(bb.board_paths(str(root)))
            if e.get("event") == "canvas_resize"]


def _sized(root):
    bb.canvas_create(str(root), "c", grid="4x4")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-resize-grid-"))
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
    ack = bb.canvas_resize(str(root), "c", "bogus")
    return {"ack": ack,
            "grid": bb.read_board(str(root))["canvases"]["c"]["grid"],
            "events": _events(root)}


def _a2(root):
    ack = bb.canvas_resize(str(root), "c", None)
    return {"ack": ack,
            "grid": bb.read_board(str(root))["canvases"]["c"]["grid"],
            "events": _events(root)}


def _a3(root):
    empty = bb.canvas_resize(str(root), "c", "")
    blank = bb.canvas_resize(str(root), "c", "   ")
    return {"empty": empty, "blank": blank,
            "grid": bb.read_board(str(root))["canvases"]["c"]["grid"],
            "events": _events(root)}


def _a4(root):
    lower = bb.canvas_resize(str(root), "c", " 6x3 ")
    upper = bb.canvas_resize(str(root), "c", " 8X2 ")
    return {"lower": lower, "upper": upper,
            "grid": bb.read_board(str(root))["canvases"]["c"]["grid"],
            "events": _events(root)}


def _a5(root):
    ack = bb.canvas_resize(str(root), "c", [7, 5])
    return {"ack": ack,
            "grid": bb.read_board(str(root))["canvases"]["c"]["grid"],
            "events": _events(root)}


def _a6(root):
    zero = bb.canvas_resize(str(root), "c", "0x0")
    zero_grid = bb.read_board(str(root))["canvases"]["c"]["grid"]
    extreme = bb.canvas_resize(str(root), "c", "999x999")
    return {"zero": zero, "zero_grid": zero_grid, "extreme": extreme,
            "grid": bb.read_board(str(root))["canvases"]["c"]["grid"],
            "max_grid": bb.MAX_GRID, "events": _events(root)}


def _a7(root):
    same = bb.canvas_resize(str(root), "c", "4x4")
    ghost = bb.canvas_resize(str(root), "ghost", "8x4")
    return {"same": same, "ghost": ghost,
            "grid": bb.read_board(str(root))["canvases"]["c"]["grid"],
            "events": _events(root)}


def _a8(root):
    bb.canvas_set(str(root), "c", "a", "A", kind="decision")
    resized = bb.canvas_resize(str(root), "c", "6x6")
    free = bb.canvas_create(str(root), "free")
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"resized": resized, "free": free, "board": board,
            "rebuilt": rebuilt,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        r["ack"] == {"ok": False,
                     "error": "canvas-resize needs a valid --grid WxH"}
        and r["grid"] == [4, 4] and r["events"] == [],
        f"ack={r['ack']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": False,
                     "error": "canvas-resize needs a valid --grid WxH"}
        and r["grid"] == [4, 4] and r["events"] == [],
        f"ack={r['ack']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["empty"] == {"ok": False,
                       "error": "canvas-resize needs a valid --grid WxH"}
        and r["blank"] == {"ok": False,
                           "error": "canvas-resize needs a valid --grid WxH"}
        and r["grid"] == [4, 4] and r["events"] == [],
        f"empty={r['empty']} blank={r['blank']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["lower"] == {"ok": True, "canvas": "c", "grid": [6, 3]}
        and r["upper"] == {"ok": True, "canvas": "c", "grid": [8, 2]}
        and r["grid"] == [8, 2]
        and [e["grid"] for e in r["events"]] == [[6, 3], [8, 2]],
        f"lower={r['lower']} upper={r['upper']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "grid": [7, 5]}
        and r["grid"] == [7, 5]
        and [e["grid"] for e in r["events"]] == [[7, 5]],
        f"ack={r['ack']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["zero"] == {"ok": True, "canvas": "c", "grid": [1, 1]}
        and r["zero_grid"] == [1, 1]
        and r["extreme"] == {"ok": True, "canvas": "c",
                             "grid": [r["max_grid"], r["max_grid"]]}
        and r["grid"] == [r["max_grid"], r["max_grid"]]
        and [e["grid"] for e in r["events"]] == [
            [1, 1], [r["max_grid"], r["max_grid"]]],
        f"zero={r['zero']} zero_grid={r['zero_grid']} extreme={r['extreme']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["same"] == {"ok": True, "canvas": "c", "grid": [4, 4]}
        and r["ghost"] == {"ok": True, "canvas": "ghost", "grid": [8, 4]}
        and r["grid"] == [4, 4]
        and r["events"] == [],
        f"same={r['same']} ghost={r['ghost']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["resized"] == {"ok": True, "canvas": "c", "grid": [6, 6]}
        and r["free"] == {"ok": True, "canvas": "free", "grid": None,
                          "existed": False, "focused": False}
        and r["board"]["canvases"]["c"]["grid"] == [6, 6]
        and r["board"]["canvases"]["c"]["cells"]["a"]["content"] == "A"
        and r["board"]["canvases"]["c"]["cells"]["a"]["kind"] == "decision"
        and r["board"]["canvases"]["free"]["grid"] is None
        and r["rebuilt"]["canvases"] == r["board"]["canvases"]
        and r["drift"] is True,
        f"resized={r['resized']} free={r['free']} board={r['board']} rebuilt={r['rebuilt']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_sized, _a1),
    (_sized, _a2),
    (_sized, _a3),
    (_sized, _a4),
    (_sized, _a5),
    (_sized, _a6),
    (_sized, _a7),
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
    print(f"canvas_resize_grid_validation_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
