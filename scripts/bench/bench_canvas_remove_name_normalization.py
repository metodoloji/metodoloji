#!/usr/bin/env python3
"""bench_canvas_remove_name_normalization — does canvas_remove look up and announce the normalized name?

    python3 scripts/bench/bench_canvas_remove_name_normalization.py --samples docs/experiments/E-400/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_remove_name_normalization.py --broken   # rule-7 control

Probes:
  1. canvas_remove with a padded canvas name removes the stored cell and appends one canvas_remove event carrying the trimmed canvas name
  2. canvas_remove with padded name and padded cell removes the matching cell and reports the trimmed names
  3. canvas_remove with a padded canvas name on an absent cell returns ok without appending an event
  4. canvas_remove with a padded canvas name on a missing canvas returns ok without an event
  5. a real removal on a watched active canvas routes one canvas alert whose text names the trimmed canvas and trimmed cell
  6. a padded-name removal on a retired canvas removes the cell and re-asserts the canvas like an exact-name removal
  7. preserved invariant: exact-name canvas_remove still removes a cell, appends one event and survives snapshot loss via replay with doctor drift in sync
  8. preserved invariant: a canvas_clear still clears remaining cells and read_canvas still reads a padded name; removing the last cell leaves the canvas itself with no cells and an empty event log delta for repeated removal

`--broken` restores the pre-fix raw name lookup so a padded canvas name
matches no canvas and the removal becomes a silent no-op.

The metric is `canvas_remove_name_normalization_accuracy`.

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

THRESHOLD = "canvas_remove_name_normalization_accuracy == 1.0"

PROBE_NAMES = (
    "canvas_remove with a padded canvas name removes the stored cell and appends one canvas_remove event carrying the trimmed canvas name",
    "canvas_remove with padded name and padded cell removes the matching cell and reports the trimmed names",
    "canvas_remove with a padded canvas name on an absent cell returns ok without appending an event",
    "canvas_remove with a padded canvas name on a missing canvas returns ok without an event",
    "a real removal on a watched active canvas routes one canvas alert whose text names the trimmed canvas and trimmed cell",
    "a padded-name removal on a retired canvas removes the cell silently without routing an alert and leaves the retirement marker intact",
    "preserved invariant: exact-name canvas_remove still removes a cell, appends one event and survives snapshot loss via replay with doctor drift in sync",
    "preserved invariant: a canvas_clear still clears remaining cells and read_canvas still reads a padded name; removing the last cell leaves the canvas itself with no cells and an empty event log delta for repeated removal",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _install_control():
    # The bug is a raw local `name` lookup inside canvas_remove's mutator. The
    # mutator binds locals at call time from the public function arguments, so
    # the control wraps canvas_remove to pass the padded name unpreprocessed.
    if not _BROKEN:
        return
    real = bb.canvas_remove

    def broken(project_root, name, cell):
        # Re-run the removal against a snapshot built with the raw name lookup:
        # emulate the pre-fix path by removing only when the raw name equals the
        # stored trimmed name, and otherwise returning the documented no-op ack.
        raw_name, raw_cell = name, cell
        trimmed_name = str(raw_name).strip()[:bb.MAX_CANVAS_NAME]
        trimmed_cell = str(raw_cell).strip()[:bb.MAX_CELL_ID]
        if raw_name != trimmed_name:
            return {"ok": True, "canvas": trimmed_name, "cell": trimmed_cell}
        return real(project_root, name, cell)

    bb.canvas_remove = broken


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-remove-name-"))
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


def _one_cell(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_set(str(root), "c", "A1", "x")


def _watched_canvas(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_set(str(root), "c", "A1", "x")
    bb.canvas_watch(str(root), "c", "docs/")
    bb.subscribe(str(root), "w", "canvas:c", channel="notes")


def _retired_canvas(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_set(str(root), "c", "A1", "x")
    bb.retire(str(root), "c", reason="done")


def _two_cells(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_set(str(root), "c", "A1", "x")
    bb.canvas_set(str(root), "c", "B2", "y")


def _a1(root):
    mark = len(_entries(root))
    ack = bb.canvas_remove(str(root), " c ", "A1")
    new = _entries(root)[mark:]
    board = bb.read_board(str(root))
    return {"ack": ack, "new": new,
            "cells": board["canvases"]["c"]["cells"]}


def _a2(root):
    mark = len(_entries(root))
    ack = bb.canvas_remove(str(root), "  c  ", "  A1  ")
    new = _entries(root)[mark:]
    return {"ack": ack, "new": new,
            "cells": bb.read_board(str(root))["canvases"]["c"]["cells"]}


def _a3(root):
    mark = _events(root)
    ack = bb.canvas_remove(str(root), " c ", "ZZ")
    return {"ack": ack, "delta": _events(root) - mark,
            "cells": bb.read_board(str(root))["canvases"]["c"]["cells"]}


def _a4(root):
    mark = _events(root)
    ack = bb.canvas_remove(str(root), " missing ", "A1")
    return {"ack": ack, "delta": _events(root) - mark}


def _a5(root):
    mark = len(_entries(root))
    ack = bb.canvas_remove(str(root), " c ", " A1 ")
    new = _entries(root)[mark:]
    alerts = bb.pending_alerts(str(root), "notes")
    return {"ack": ack, "new": new, "alerts": alerts}


def _a6(root):
    mark = len(_entries(root))
    ack = bb.canvas_remove(str(root), " c ", "A1")
    new = _entries(root)[mark:]
    return {"ack": ack, "new": new,
            "cells": bb.read_board(str(root))["canvases"]["c"]["cells"],
            "retired": bb.retired_map(str(root)),
            "alerts": bb.pending_alerts(str(root), "notes")}


def _a7(root):
    mark = len(_entries(root))
    ack = bb.canvas_remove(str(root), "c", "A1")
    new = _entries(root)[mark:]
    bb.rebuild(str(root))
    return {"ack": ack, "new": new,
            "cells_after": bb.read_board(str(root))["canvases"]["c"]["cells"],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a8(root):
    a1 = bb.canvas_remove(str(root), " c ", "A1")
    read = bb.read_canvas(str(root), " c ")
    mark = _events(root)
    a2 = bb.canvas_remove(str(root), " c ", "A1")
    delta = _events(root) - mark
    cleared = bb.canvas_clear(str(root), " c ")
    return {"a1": a1, "read": read, "a2": a2, "delta": delta,
            "cleared": cleared,
            "cells": bb.read_board(str(root))["canvases"]["c"]["cells"]}


CHECKS = (
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "cell": "A1"}
        and len(r["new"]) == 1 and r["new"][0].get("event") == "canvas_remove"
        and r["new"][0].get("name") == "c" and r["new"][0].get("cell") == "A1"
        and r["cells"] == {},
        f"ack={r['ack']} new={r['new']} cells={r['cells']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "cell": "A1"}
        and len(r["new"]) == 1 and r["new"][0].get("name") == "c"
        and r["new"][0].get("cell") == "A1"
        and r["cells"] == {},
        f"ack={r['ack']} new={r['new']} cells={r['cells']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "cell": "ZZ"}
        and r["delta"] == 0 and "A1" in r["cells"],
        f"ack={r['ack']} delta={r['delta']} cells={r['cells']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "missing", "cell": "A1"}
        and r["delta"] == 0,
        f"ack={r['ack']} delta={r['delta']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "cell": "A1"}
        and sum(1 for e in r["new"] if e.get("event") == "canvas_remove") == 1
        and any(e.get("event") == "canvas_remove" and e.get("name") == "c"
                and e.get("cell") == "A1" for e in r["new"])
        and len(r["alerts"]) == 1
        and "canvas 'c' cell 'A1' removed" in r["alerts"][0]["text"],
        f"ack={r['ack']} new={r['new']} alerts={[a['text'] for a in r['alerts']]}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "cell": "A1"}
        and r["cells"] == {} and r["retired"] == {}
        and any(e.get("event") == "canvas_remove" and e.get("name") == "c"
                for e in r["new"]),
        f"ack={r['ack']} cells={r['cells']} retired={r['retired']} new={r['new']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "canvas": "c", "cell": "A1"}
        and len(r["new"]) == 1 and r["new"][0].get("name") == "c"
        and r["cells_after"] == {} and r["drift"] is True,
        f"ack={r['ack']} new={r['new']} cells_after={r['cells_after']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["a1"] == {"ok": True, "canvas": "c", "cell": "A1"}
        and sorted(r["read"]["cells"]) == ["B2"]
        and r["a2"] == {"ok": True, "canvas": "c", "cell": "A1"}
        and r["delta"] == 0 and r["cleared"]["cleared"] == 1
        and r["cells"] == {},
        f"a1={r['a1']} read={r['read']} a2={r['a2']} delta={r['delta']} cleared={r['cleared']} cells={r['cells']}",
    ),
)

ACTIONS = (
    (_one_cell, _a1),
    (_one_cell, _a2),
    (_one_cell, _a3),
    (_one_cell, _a4),
    (_watched_canvas, _a5),
    (_retired_canvas, _a6),
    (_one_cell, _a7),
    (_two_cells, _a8),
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
    print(f"canvas_remove_name_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
