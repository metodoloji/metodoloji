#!/usr/bin/env python3
"""bench_canvas_coordinate_normalization — do canvas writers validate x/y?

    python3 scripts/bench/bench_canvas_coordinate_normalization.py --samples docs/experiments/E-420/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_coordinate_normalization.py --broken   # rule-7 control

Probes:
  1. canvas_set with non-integer strings, lists, floats or booleans as x or y is refused with an error, appends no event and leaves cells unchanged
  2. canvas_move with invalid x or y is refused with an error, appends no event and leaves source and destination cells unchanged
  3. an invalid coordinate on an existing cell leaves its prior content, kind and coordinates intact
  4. canvas_set trims and converts integer-string coordinates to ints in the event and board, and treats blank or None coordinates as omitted
  5. a self-move reposition with padded integer-string coordinates updates the cell with int coordinates and appends one event
  6. an invalid coordinate call on a retired canvas leaves its cells and retirement marker unchanged and appends no event
  7. a valid coordinate set and move on a retired canvas re-asserts the canvas and rebuilds identically from the event log with doctor drift in sync
  8. preserved invariant: valid integer coordinates, None coordinates, padded selectors, no-op detection, snapshot replay and doctor drift stay intact

`--broken` disables coordinate normalization, restoring the pre-fix raw
pass-through of x and y into events and cells.

The metric is `canvas_coordinate_normalization_accuracy`.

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

THRESHOLD = "canvas_coordinate_normalization_accuracy == 1.0"

PROBE_NAMES = (
    "canvas_set with non-integer strings, lists, floats or booleans as x or y is refused with an error, appends no event and leaves cells unchanged",
    "canvas_move with invalid x or y is refused with an error, appends no event and leaves source and destination cells unchanged",
    "an invalid coordinate on an existing cell leaves its prior content, kind and coordinates intact",
    "canvas_set trims and converts integer-string coordinates to ints in the event and board, and treats blank or None coordinates as omitted",
    "a self-move reposition with padded integer-string coordinates updates the cell with int coordinates and appends one event",
    "an invalid coordinate call on a retired canvas leaves its cells and retirement marker unchanged and appends no event",
    "a valid coordinate set and move on a retired canvas re-asserts the canvas and rebuilds identically from the event log with doctor drift in sync",
    "preserved invariant: valid integer coordinates, None coordinates, padded selectors, no-op detection, snapshot replay and doctor drift stay intact",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        cv._normalized_coord = lambda value: (True, value)


def _events(root, kind=None) -> list[dict]:
    rows = bb.event_entries(bb.board_paths(str(root)))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def _with_two_cells(root):
    bb.canvas_create(str(root), "c", grid="4x4")
    bb.canvas_set(str(root), "c", "A", "alpha", kind="decision", x=1, y=2)
    bb.canvas_set(str(root), "c", "B", "beta", kind="note", x=5, y=6)


def _with_retired_two_cells(root):
    _with_two_cells(root)
    bb.retire(str(root), "c", reason="old")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-coord-"))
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
    acks = []
    for bad in ("abc", [1], 3.5, True):
        acks.append(bb.canvas_set(str(root), "c", "A", "x", x=bad))
        acks.append(bb.canvas_set(str(root), "c", "A", "x", y=bad))
    board = bb.read_board(str(root))
    return {"acks": acks, "cells": board["canvases"]["c"]["cells"],
            "events": _events(root)[before:]}


def _a2(root):
    before = len(_events(root))
    acks = []
    for bad in ("abc", [1], 3.5, False):
        acks.append(bb.canvas_move(str(root), "c", "A", "C3", x=bad))
        acks.append(bb.canvas_move(str(root), "c", "A", "C3", y=bad))
    board = bb.read_board(str(root))
    return {"acks": acks, "cells": board["canvases"]["c"]["cells"],
            "events": _events(root)[before:]}


def _a3(root):
    before = len(_events(root))
    ack = bb.canvas_set(str(root), "c", "A", "changed", kind="risk",
                        x="abc", y=9)
    board = bb.read_board(str(root))
    return {"ack": ack, "cell": board["canvases"]["c"]["cells"]["A"],
            "events": _events(root)[before:]}


def _a4(root):
    before = len(_events(root))
    first = bb.canvas_set(str(root), "c", "C3", "gamma",
                          x=" 7 ", y=" 8 ")
    second = bb.canvas_set(str(root), "c", "D4", "delta",
                           x="   ", y=None)
    board = bb.read_board(str(root))
    return {"first": first, "second": second,
            "cells": board["canvases"]["c"]["cells"],
            "events": _events(root)[before:]}


def _a5(root):
    before = len(_events(root))
    ack = bb.canvas_move(str(root), "c", "A", "A", x=" 10 ", y=" 20 ")
    board = bb.read_board(str(root))
    return {"ack": ack, "cells": board["canvases"]["c"]["cells"],
            "events": _events(root)[before:]}


def _a6(root):
    before = len(_events(root))
    set_ack = bb.canvas_set(str(root), "c", "A", "x", x="abc")
    move_ack = bb.canvas_move(str(root), "c", "A", "C3", y=[1])
    board = bb.read_board(str(root))
    return {"set": set_ack, "move": move_ack,
            "cells": board["canvases"]["c"]["cells"],
            "retired": board["retired"], "events": _events(root)[before:]}


def _a7(root):
    before = len(_events(root))
    set_ack = bb.canvas_set(str(root), "c", "A", "alpha2",
                            x=" 3 ", y=4)
    move_ack = bb.canvas_move(str(root), "c", "A", "T9",
                              x=" 5 ", y=" 6 ")
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"set": set_ack, "move": move_ack, "board": board,
            "rebuilt": rebuilt, "events": _events(root)[before:],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a8(root):
    before = len(_events(root))
    made = bb.canvas_set(str(root), "c", "A1", "note", x=1, y=None)
    noop = bb.canvas_set(str(root), "c", "A1", "note", x=1, y=None)
    events_after_noop = _events(root)[before:]
    moved = bb.canvas_move(str(root), " c ", " A1 ", " B2 ", x=4, y=5)
    blank_noop = bb.canvas_move(str(root), "c", "B2", "B2",
                                x="   ", y=None)
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"made": made, "noop": noop, "events_after_noop": events_after_noop,
            "moved": moved, "blank_noop": blank_noop, "board": board,
            "rebuilt": rebuilt, "events": _events(root)[before:],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


SET_ERROR = {"ok": False, "error": "canvas-set needs integer --x/--y coords"}
MOVE_ERROR = {"ok": False, "error": "canvas-move needs integer --x/--y coords"}


def _two_cells_intact(cells):
    return (set(cells) == {"A", "B"}
            and cells["A"]["content"] == "alpha"
            and cells["A"]["kind"] == "decision"
            and cells["A"]["x"] == 1 and cells["A"]["y"] == 2
            and cells["B"]["content"] == "beta"
            and cells["B"]["x"] == 5 and cells["B"]["y"] == 6)


CHECKS = (
    lambda root, r: (
        r["acks"] == [SET_ERROR] * 8 and _two_cells_intact(r["cells"])
        and r["events"] == [],
        f"acks={r['acks']} cells={r['cells']} events={r['events']}",
    ),
    lambda root, r: (
        r["acks"] == [MOVE_ERROR] * 8 and _two_cells_intact(r["cells"])
        and r["events"] == [],
        f"acks={r['acks']} cells={r['cells']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == SET_ERROR
        and r["cell"]["content"] == "alpha"
        and r["cell"]["kind"] == "decision"
        and r["cell"]["x"] == 1 and r["cell"]["y"] == 2
        and r["events"] == [],
        f"ack={r['ack']} cell={r['cell']} events={r['events']}",
    ),
    lambda root, r: (
        r["first"] == {"ok": True, "canvas": "c", "cell": "C3", "cells": 3}
        and r["second"] == {"ok": True, "canvas": "c", "cell": "D4", "cells": 4}
        and r["cells"]["C3"]["x"] == 7 and r["cells"]["C3"]["y"] == 8
        and r["cells"]["D4"]["x"] is None and r["cells"]["D4"]["y"] is None
        and len(r["events"]) == 2
        and r["events"][0]["x"] == 7 and r["events"][0]["y"] == 8
        and r["events"][1]["x"] is None and r["events"][1]["y"] is None,
        f"first={r['first']} second={r['second']} cells={r['cells']} "
        f"events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "from": "A", "to": "A",
                     "moved": True}
        and r["cells"]["A"]["x"] == 10 and r["cells"]["A"]["y"] == 20
        and r["cells"]["A"]["content"] == "alpha"
        and r["cells"]["A"]["kind"] == "decision"
        and r["cells"]["B"]["content"] == "beta"
        and len(r["events"]) == 1
        and r["events"][0]["x"] == 10 and r["events"][0]["y"] == 20,
        f"ack={r['ack']} cells={r['cells']} events={r['events']}",
    ),
    lambda root, r: (
        r["set"] == SET_ERROR and r["move"] == MOVE_ERROR
        and _two_cells_intact(r["cells"])
        and "c" in r["retired"] and r["events"] == [],
        f"set={r['set']} move={r['move']} cells={r['cells']} "
        f"retired={r['retired']} events={r['events']}",
    ),
    lambda root, r: (
        r["set"]["ok"] is True and r["move"]["ok"] is True
        and r["board"]["retired"] == {}
        and set(r["board"]["canvases"]["c"]["cells"]) == {"T9", "B"}
        and r["board"]["canvases"]["c"]["cells"]["T9"]["x"] == 5
        and r["board"]["canvases"]["c"]["cells"]["T9"]["y"] == 6
        and len(r["events"]) == 2
        and r["events"][0]["event"] == "canvas_cell"
        and r["events"][0]["x"] == 3 and r["events"][0]["y"] == 4
        and r["events"][1]["event"] == "canvas_move"
        and r["events"][1]["x"] == 5 and r["events"][1]["y"] == 6
        and r["rebuilt"]["canvases"] == r["board"]["canvases"]
        and r["rebuilt"]["retired"] == r["board"]["retired"]
        and r["drift"] is True,
        f"set={r['set']} move={r['move']} board={r['board']} "
        f"rebuilt={r['rebuilt']} events={r['events']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["made"] == {"ok": True, "canvas": "c", "cell": "A1", "cells": 3}
        and r["noop"] == {"ok": True, "canvas": "c", "cell": "A1", "cells": 3}
        and len(r["events_after_noop"]) == 1
        and r["moved"] == {"ok": True, "canvas": "c", "from": "A1",
                           "to": "B2", "moved": True}
        and r["blank_noop"] == {"ok": True, "canvas": "c", "from": "B2",
                                "to": "B2", "moved": False}
        and set(r["board"]["canvases"]["c"]["cells"]) == {"A", "B", "B2"}
        and r["board"]["canvases"]["c"]["cells"]["B2"]["x"] == 4
        and r["board"]["canvases"]["c"]["cells"]["B2"]["y"] == 5
        and len(r["events"]) == 2
        and r["rebuilt"]["canvases"] == r["board"]["canvases"]
        and r["drift"] is True,
        f"made={r['made']} noop={r['noop']} "
        f"events_after_noop={r['events_after_noop']} moved={r['moved']} "
        f"blank_noop={r['blank_noop']} board={r['board']} "
        f"rebuilt={r['rebuilt']} events={r['events']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_with_two_cells, _a1),
    (_with_two_cells, _a2),
    (_with_two_cells, _a3),
    (_with_two_cells, _a4),
    (_with_two_cells, _a5),
    (_with_retired_two_cells, _a6),
    (_with_retired_two_cells, _a7),
    (_with_two_cells, _a8),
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
    print(f"canvas_coordinate_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
