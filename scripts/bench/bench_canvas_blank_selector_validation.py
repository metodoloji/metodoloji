#!/usr/bin/env python3
"""bench_canvas_blank_selector_validation — do canvas writes refuse blank names?

    python3 scripts/bench/bench_canvas_blank_selector_validation.py --samples docs/experiments/E-415/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_blank_selector_validation.py --broken   # rule-7 control

Probes:
  1. canvas_remove with an empty, None or whitespace-only canvas name is refused with an error, appends no event and leaves the cell in place
  2. canvas_remove with an empty, None or whitespace-only cell is refused with an error, appends no event and leaves the cell in place
  3. canvas_clear with an empty, None or whitespace-only canvas name is refused with an error and appends no event
  4. canvas_resize with an empty, None or whitespace-only canvas name and a valid grid is refused with an error, appends no event and leaves the canvas grid unchanged
  5. padded canvas and cell selectors on remove, clear and resize still resolve the stored canvas and append one event each with trimmed payload fields
  6. valid remove, clear and resize keep their acks and no-op behavior for absent cells, missing canvases and same-grid resizes without appending events
  7. blank-name refusals leave cells, grid and retirement markers untouched across a snapshot rebuild
  8. preserved invariant: valid edits on a retired canvas still re-assert it, and rebuilding from the event log after valid writes matches the snapshot with doctor drift in sync

`--broken` disables the shared blank-selector guard, restoring the pre-fix
writers that return ok with an empty canvas name and no event.

The metric is `canvas_blank_selector_validation_accuracy`.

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

THRESHOLD = "canvas_blank_selector_validation_accuracy == 1.0"

PROBE_NAMES = (
    "canvas_remove with an empty, None or whitespace-only canvas name is refused with an error, appends no event and leaves the cell in place",
    "canvas_remove with an empty, None or whitespace-only cell is refused with an error, appends no event and leaves the cell in place",
    "canvas_clear with an empty, None or whitespace-only canvas name is refused with an error and appends no event",
    "canvas_resize with an empty, None or whitespace-only canvas name and a valid grid is refused with an error, appends no event and leaves the canvas grid unchanged",
    "padded canvas and cell selectors on remove, clear and resize still resolve the stored canvas and append one event each with trimmed payload fields",
    "valid remove, clear and resize keep their acks and no-op behavior for absent cells, missing canvases and same-grid resizes without appending events",
    "blank-name refusals leave cells, grid and retirement markers untouched across a snapshot rebuild",
    "preserved invariant: valid edits on a retired canvas still re-assert it, and rebuilding from the event log after valid writes matches the snapshot with doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        cv._canvas_selector_refusal = lambda *args, **kwargs: None


def _events(root, kind=None) -> list[dict]:
    rows = bb.event_entries(bb.board_paths(str(root)))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def _with_canvas(root):
    bb.canvas_create(str(root), "c", grid="4x4")
    bb.canvas_set(str(root), "c", "A1", "x", kind="decision", x=1, y=2)


def _with_two_cells(root):
    _with_canvas(root)
    bb.canvas_set(str(root), "c", "B2", "y")


def _with_retired(root):
    _with_two_cells(root)
    bb.retire(str(root), "c", reason="old")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-blank-selector-"))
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
    before = len(_events(root))
    acks = [bb.canvas_remove(str(root), bad, "A1") for bad in ("", None, "   ")]
    board = bb.read_board(str(root))
    return {"acks": acks, "cells": board["canvases"]["c"]["cells"],
            "events": _events(root)[before:]}


def _a2(root):
    before = len(_events(root))
    acks = [bb.canvas_remove(str(root), "c", bad) for bad in ("", None, "   ")]
    board = bb.read_board(str(root))
    return {"acks": acks, "cells": board["canvases"]["c"]["cells"],
            "events": _events(root)[before:]}


def _a3(root):
    before = len(_events(root))
    acks = [bb.canvas_clear(str(root), bad) for bad in ("", None, "   ")]
    board = bb.read_board(str(root))
    return {"acks": acks, "cells": board["canvases"]["c"]["cells"],
            "events": _events(root)[before:]}


def _a4(root):
    before = len(_events(root))
    acks = [bb.canvas_resize(str(root), bad, "2x2") for bad in ("", None, "   ")]
    board = bb.read_board(str(root))
    return {"acks": acks, "grid": board["canvases"]["c"]["grid"],
            "events": _events(root)[before:]}


def _a5(root):
    before = len(_events(root))
    remove = bb.canvas_remove(str(root), " c ", " A1 ")
    clear = bb.canvas_clear(str(root), "  c  ")
    bb.canvas_set(str(root), "c", "C3", "z")
    bb.canvas_set(str(root), "c", "D4", "w")
    before_clear2 = len(_events(root))
    clear2 = bb.canvas_clear(str(root), " c ")
    resize = bb.canvas_resize(str(root), " c ", " 6x3 ")
    board = bb.read_board(str(root))
    return {"remove": remove, "clear": clear, "clear2": clear2,
            "resize": resize, "cells": board["canvases"]["c"]["cells"],
            "grid": board["canvases"]["c"]["grid"],
            "events": _events(root)[before:],
            "clear2_events": _events(root)[before_clear2:]}


def _a6(root):
    before = len(_events(root))
    remove = bb.canvas_remove(str(root), "c", "A1")
    n1 = len(_events(root))
    remove_absent = bb.canvas_remove(str(root), "c", "A1")
    remove_missing = bb.canvas_remove(str(root), "ghost", "A1")
    n2 = len(_events(root))
    clear = bb.canvas_clear(str(root), "c")
    n3 = len(_events(root))
    clear_empty = bb.canvas_clear(str(root), "c")
    clear_missing = bb.canvas_clear(str(root), "ghost")
    n4 = len(_events(root))
    resize_same = bb.canvas_resize(str(root), "c", "4x4")
    resize_missing = bb.canvas_resize(str(root), "ghost", "8x8")
    n5 = len(_events(root))
    resize = bb.canvas_resize(str(root), "c", "6x2")
    return {"remove": remove, "remove_absent": remove_absent,
            "remove_missing": remove_missing, "clear": clear,
            "clear_empty": clear_empty, "clear_missing": clear_missing,
            "resize_same": resize_same, "resize_missing": resize_missing,
            "resize": resize,
            "deltas": [n1 - before, n2 - n1, n3 - n2, n4 - n3, n5 - n4,
                       len(_events(root)) - n5]}


def _a7(root):
    before = len(_events(root))
    acks = [
        bb.canvas_remove(str(root), "", "A1"),
        bb.canvas_clear(str(root), ""),
        bb.canvas_resize(str(root), "", "2x2"),
    ]
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"acks": acks, "board": board, "rebuilt": rebuilt,
            "events": _events(root)[before:],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a8(root):
    remove = bb.canvas_remove(str(root), "c", "A1")
    clear = bb.canvas_clear(str(root), "c")
    resize = bb.canvas_resize(str(root), "c", "6x6")
    before = bb.read_board(str(root))
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"remove": remove, "clear": clear, "resize": resize,
            "before": before, "after": after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


ERROR_REMOVE = {"ok": False, "error": "canvas-remove needs --name and --cell"}
ERROR_CLEAR = {"ok": False, "error": "canvas-clear needs --name"}
ERROR_RESIZE = {"ok": False, "error": "canvas-resize needs --name"}


def _only_a1(cells):
    return (list(cells) == ["A1"]
            and cells["A1"]["content"] == "x"
            and cells["A1"]["kind"] == "decision"
            and cells["A1"]["x"] == 1 and cells["A1"]["y"] == 2)


CHECKS = (
    lambda root, r: (
        r["acks"] == [ERROR_REMOVE, ERROR_REMOVE, ERROR_REMOVE]
        and _only_a1(r["cells"]) and r["events"] == [],
        f"acks={r['acks']} cells={r['cells']} events={r['events']}",
    ),
    lambda root, r: (
        r["acks"] == [ERROR_REMOVE, ERROR_REMOVE, ERROR_REMOVE]
        and _only_a1(r["cells"]) and r["events"] == [],
        f"acks={r['acks']} cells={r['cells']} events={r['events']}",
    ),
    lambda root, r: (
        r["acks"] == [ERROR_CLEAR, ERROR_CLEAR, ERROR_CLEAR]
        and _only_a1(r["cells"]) and r["events"] == [],
        f"acks={r['acks']} cells={r['cells']} events={r['events']}",
    ),
    lambda root, r: (
        r["acks"] == [ERROR_RESIZE, ERROR_RESIZE, ERROR_RESIZE]
        and r["grid"] == [4, 4] and r["events"] == [],
        f"acks={r['acks']} grid={r['grid']} events={r['events']}",
    ),
    lambda root, r: (
        r["remove"] == {"ok": True, "canvas": "c", "cell": "A1"}
        and r["clear"] == {"ok": True, "canvas": "c", "cleared": 1}
        and r["clear2"] == {"ok": True, "canvas": "c", "cleared": 2}
        and r["resize"] == {"ok": True, "canvas": "c", "grid": [6, 3]}
        and r["cells"] == {} and r["grid"] == [6, 3]
        and [(e["event"], e.get("name"), e.get("cell"), e.get("grid"))
             for e in r["events"]]
        == [("canvas_remove", "c", "A1", None),
            ("canvas_clear", "c", None, None),
            ("canvas_cell", "c", "C3", None),
            ("canvas_cell", "c", "D4", None),
            ("canvas_clear", "c", None, None),
            ("canvas_resize", "c", None, [6, 3])]
        and [e["event"] for e in r["clear2_events"]]
        == ["canvas_clear", "canvas_resize"],
        f"remove={r['remove']} clear={r['clear']} clear2={r['clear2']} "
        f"resize={r['resize']} cells={r['cells']} grid={r['grid']} "
        f"events={r['events']} clear2_events={r['clear2_events']}",
    ),
    lambda root, r: (
        r["remove"] == {"ok": True, "canvas": "c", "cell": "A1"}
        and r["remove_absent"] == {"ok": True, "canvas": "c", "cell": "A1"}
        and r["remove_missing"] == {"ok": True, "canvas": "ghost", "cell": "A1"}
        and r["clear"] == {"ok": True, "canvas": "c", "cleared": 1}
        and r["clear_empty"] == {"ok": True, "canvas": "c", "cleared": 0}
        and r["clear_missing"] == {"ok": True, "canvas": "ghost", "cleared": 0}
        and r["resize_same"] == {"ok": True, "canvas": "c", "grid": [4, 4]}
        and r["resize_missing"] == {"ok": True, "canvas": "ghost",
                                    "grid": [8, 8]}
        and r["resize"] == {"ok": True, "canvas": "c", "grid": [6, 2]}
        and r["deltas"] == [1, 0, 1, 0, 0, 1],
        f"remove={r['remove']} remove_absent={r['remove_absent']} "
        f"remove_missing={r['remove_missing']} clear={r['clear']} "
        f"clear_empty={r['clear_empty']} clear_missing={r['clear_missing']} "
        f"resize_same={r['resize_same']} resize_missing={r['resize_missing']} "
        f"resize={r['resize']} deltas={r['deltas']}",
    ),
    lambda root, r: (
        r["acks"] == [ERROR_REMOVE, ERROR_CLEAR, ERROR_RESIZE]
        and r["events"] == []
        and set(r["board"]["canvases"]["c"]["cells"]) == {"A1", "B2"}
        and r["board"]["canvases"]["c"]["grid"] == [4, 4]
        and "c" in r["board"]["retired"]
        and r["rebuilt"]["canvases"] == r["board"]["canvases"]
        and r["rebuilt"]["retired"] == r["board"]["retired"]
        and r["drift"] is True,
        f"acks={r['acks']} events={r['events']} board={r['board']} "
        f"rebuilt={r['rebuilt']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["remove"] == {"ok": True, "canvas": "c", "cell": "A1"}
        and r["clear"] == {"ok": True, "canvas": "c", "cleared": 1}
        and r["resize"] == {"ok": True, "canvas": "c", "grid": [6, 6]}
        and r["before"]["canvases"]["c"]["grid"] == [6, 6]
        and r["before"]["canvases"]["c"]["cells"] == {}
        and r["before"]["retired"] == {}
        and r["after"]["canvases"] == r["before"]["canvases"]
        and r["after"]["retired"] == r["before"]["retired"]
        and r["drift"] is True,
        f"remove={r['remove']} clear={r['clear']} resize={r['resize']} "
        f"before={r['before']} after={r['after']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_with_canvas, _a1),
    (_with_canvas, _a2),
    (_with_canvas, _a3),
    (_with_canvas, _a4),
    (_with_two_cells, _a5),
    (_with_two_cells, _a6),
    (_with_retired, _a7),
    (_with_retired, _a8),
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
    print(f"canvas_blank_selector_validation_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
