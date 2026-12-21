#!/usr/bin/env python3
"""bench_canvas_move_destination_guard — does canvas move avoid overwriting cells?

    python3 scripts/bench/bench_canvas_move_destination_guard.py --samples docs/experiments/E-416/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_move_destination_guard.py --broken   # rule-7 control

Probes:
  1. moving a cell onto an occupied destination on an active canvas is refused with an error, appends no event and leaves both cells unchanged
  2. moving onto an occupied destination on a retired canvas is refused, leaves both cells and the retirement marker unchanged and appends no event
  3. moving onto a padded destination that trims to an occupied cell is refused with no event
  4. moving a padded source to a padded empty destination moves content, kind and coordinates under the trimmed ids and appends one event
  5. a self-move reposition with new x and y on the cell's own id still updates coordinates and appends one event
  6. moving from a missing source onto an occupied destination remains ok with moved false and appends no event
  7. moving onto an empty destination on a retired canvas re-asserts the canvas and rebuilds identically from the event log with doctor drift in sync
  8. preserved invariant: a valid move to an empty id with new coordinates moves content, kind and coordinates, removes the source, leaves siblings untouched and survives snapshot replay with doctor drift in sync

`--broken` disables the occupied-destination guard, restoring the pre-fix
move that overwrote the destination cell.

The metric is `canvas_move_destination_guard_accuracy`.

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

THRESHOLD = "canvas_move_destination_guard_accuracy == 1.0"

PROBE_NAMES = (
    "moving a cell onto an occupied destination on an active canvas is refused with an error, appends no event and leaves both cells unchanged",
    "moving onto an occupied destination on a retired canvas is refused, leaves both cells and the retirement marker unchanged and appends no event",
    "moving onto a padded destination that trims to an occupied cell is refused with no event",
    "moving a padded source to a padded empty destination moves content, kind and coordinates under the trimmed ids and appends one event",
    "a self-move reposition with new x and y on the cell's own id still updates coordinates and appends one event",
    "moving from a missing source onto an occupied destination remains ok with moved false and appends no event",
    "moving onto an empty destination on a retired canvas re-asserts the canvas and rebuilds identically from the event log with doctor drift in sync",
    "preserved invariant: a valid move to an empty id with new coordinates moves content, kind and coordinates, removes the source, leaves siblings untouched and survives snapshot replay with doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        cv._move_destination_occupied = lambda cells, cell, to: False


def _move_events(root) -> list[dict]:
    return [e for e in bb.event_entries(bb.board_paths(str(root)))
            if e.get("event") == "canvas_move"]


def _with_two_cells(root):
    bb.canvas_create(str(root), "c", grid="4x4")
    bb.canvas_set(str(root), "c", "A", "alpha", kind="decision", x=1, y=2)
    bb.canvas_set(str(root), "c", "B", "beta", kind="note", x=5, y=6)


def _with_retired_two_cells(root):
    _with_two_cells(root)
    bb.retire(str(root), "c", reason="old")


def _with_third_cell(root):
    _with_two_cells(root)
    bb.canvas_set(str(root), "c", "D", "delta")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-move-dest-"))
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
    before = len(_move_events(root))
    ack = bb.canvas_move(str(root), "c", "A", "B")
    board = bb.read_board(str(root))
    return {"ack": ack, "cells": board["canvases"]["c"]["cells"],
            "events": _move_events(root)[before:]}


def _a2(root):
    before = len(_move_events(root))
    ack = bb.canvas_move(str(root), "c", "A", "B")
    board = bb.read_board(str(root))
    return {"ack": ack, "cells": board["canvases"]["c"]["cells"],
            "retired": board.get("retired", {}),
            "events": _move_events(root)[before:]}


def _a3(root):
    before = len(_move_events(root))
    ack = bb.canvas_move(str(root), "c", "A", " B ")
    board = bb.read_board(str(root))
    return {"ack": ack, "cells": board["canvases"]["c"]["cells"],
            "events": _move_events(root)[before:]}


def _a4(root):
    before = len(_move_events(root))
    ack = bb.canvas_move(str(root), " c ", " A ", " Z9 ", x=9, y=8)
    board = bb.read_board(str(root))
    return {"ack": ack, "cells": board["canvases"]["c"]["cells"],
            "events": _move_events(root)[before:]}


def _a5(root):
    before = len(_move_events(root))
    ack = bb.canvas_move(str(root), "c", "A", "A", x=10, y=20)
    board = bb.read_board(str(root))
    return {"ack": ack, "cells": board["canvases"]["c"]["cells"],
            "events": _move_events(root)[before:]}


def _a6(root):
    before = len(_move_events(root))
    ack = bb.canvas_move(str(root), "c", "zz", "B")
    board = bb.read_board(str(root))
    return {"ack": ack, "cells": board["canvases"]["c"]["cells"],
            "events": _move_events(root)[before:]}


def _a7(root):
    before = len(_move_events(root))
    ack = bb.canvas_move(str(root), "c", "A", "T9")
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"ack": ack, "board": board, "rebuilt": rebuilt,
            "events": _move_events(root)[before:],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a8(root):
    before = len(_move_events(root))
    ack = bb.canvas_move(str(root), "c", "A", "C3", x=11, y=12)
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"ack": ack, "board": board, "rebuilt": rebuilt,
            "events": _move_events(root)[before:],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _two_cells_intact(cells):
    return (set(cells) == {"A", "B"}
            and cells["A"] == {**cells["A"], "content": "alpha",
                               "kind": "decision", "x": 1, "y": 2}
            and cells["B"] == {**cells["B"], "content": "beta",
                               "kind": "note", "x": 5, "y": 6})


REFUSED = {"ok": False, "error": "canvas-move destination 'B' is occupied"}

CHECKS = (
    lambda root, r: (
        r["ack"] == REFUSED and _two_cells_intact(r["cells"])
        and r["events"] == [],
        f"ack={r['ack']} cells={r['cells']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == REFUSED and _two_cells_intact(r["cells"])
        and "c" in r["retired"] and r["events"] == [],
        f"ack={r['ack']} cells={r['cells']} retired={r['retired']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == REFUSED and _two_cells_intact(r["cells"])
        and r["events"] == [],
        f"ack={r['ack']} cells={r['cells']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "from": "A", "to": "Z9",
                     "moved": True}
        and set(r["cells"]) == {"Z9", "B"}
        and r["cells"]["Z9"]["content"] == "alpha"
        and r["cells"]["Z9"]["kind"] == "decision"
        and r["cells"]["Z9"]["x"] == 9 and r["cells"]["Z9"]["y"] == 8
        and r["cells"]["B"]["content"] == "beta"
        and len(r["events"]) == 1
        and r["events"][0]["name"] == "c"
        and r["events"][0]["cell"] == "A" and r["events"][0]["to"] == "Z9",
        f"ack={r['ack']} cells={r['cells']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "from": "A", "to": "A",
                     "moved": True}
        and r["cells"]["A"]["x"] == 10 and r["cells"]["A"]["y"] == 20
        and r["cells"]["A"]["content"] == "alpha"
        and r["cells"]["A"]["kind"] == "decision"
        and r["cells"]["B"]["content"] == "beta"
        and len(r["events"]) == 1,
        f"ack={r['ack']} cells={r['cells']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "from": "zz", "to": "B",
                     "moved": False}
        and _two_cells_intact(r["cells"]) and r["events"] == [],
        f"ack={r['ack']} cells={r['cells']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "from": "A", "to": "T9",
                     "moved": True}
        and set(r["board"]["canvases"]["c"]["cells"]) == {"T9", "B"}
        and r["board"]["canvases"]["c"]["cells"]["T9"]["content"] == "alpha"
        and r["board"]["retired"] == {}
        and len(r["events"]) == 1 and r["events"][0]["to"] == "T9"
        and r["rebuilt"]["canvases"] == r["board"]["canvases"]
        and r["rebuilt"]["retired"] == r["board"]["retired"]
        and r["drift"] is True,
        f"ack={r['ack']} board={r['board']} rebuilt={r['rebuilt']} "
        f"events={r['events']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "from": "A", "to": "C3",
                     "moved": True}
        and set(r["board"]["canvases"]["c"]["cells"]) == {"C3", "B", "D"}
        and r["board"]["canvases"]["c"]["cells"]["C3"]["content"] == "alpha"
        and r["board"]["canvases"]["c"]["cells"]["C3"]["kind"] == "decision"
        and r["board"]["canvases"]["c"]["cells"]["C3"]["x"] == 11
        and r["board"]["canvases"]["c"]["cells"]["C3"]["y"] == 12
        and r["board"]["canvases"]["c"]["cells"]["B"]["content"] == "beta"
        and r["board"]["canvases"]["c"]["cells"]["D"]["content"] == "delta"
        and len(r["events"]) == 1
        and r["rebuilt"]["canvases"] == r["board"]["canvases"]
        and r["drift"] is True,
        f"ack={r['ack']} board={r['board']} rebuilt={r['rebuilt']} "
        f"events={r['events']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_with_two_cells, _a1),
    (_with_retired_two_cells, _a2),
    (_with_two_cells, _a3),
    (_with_two_cells, _a4),
    (_with_two_cells, _a5),
    (_with_two_cells, _a6),
    (_with_retired_two_cells, _a7),
    (_with_third_cell, _a8),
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
    print(f"canvas_move_destination_guard_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
