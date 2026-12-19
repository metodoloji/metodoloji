#!/usr/bin/env python3
"""bench_retired_canvas_edit_reassert — do canvas edits re-assert a retired canvas?

    python3 scripts/bench/bench_retired_canvas_edit_reassert.py --samples docs/experiments/E-365/raw/samples.jsonl
    python3 scripts/bench/bench_retired_canvas_edit_reassert.py --broken   # rule-7 control

Probes:
  1. canvas_remove of an existing cell on a retired canvas clears its retirement marker
  2. canvas_move of an existing cell on a retired canvas clears its retirement marker
  3. canvas_resize on a retired canvas clears its retirement marker and allows a later focus
  4. canvas_clear of a non-empty retired canvas clears its retirement marker
  5. rebuild from the event log after a retired-canvas clear keeps it unretired
  6. preserved invariant: canvas_remove of an absent cell on a retired canvas leaves it retired
  7. preserved invariant: canvas_clear of an empty retired canvas leaves it retired
  8. preserved invariant: canvas_move, canvas_resize and canvas_clear on an active canvas keep their changes and stay unretired

`--broken` disables canvas-edit re-assertion (the pre-fix fold), so edits
store changes while the retired marker stays.

The metric is `retired_canvas_edit_reassert_accuracy`.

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
from modules import blackboard_fold as fold  # noqa: E402

THRESHOLD = "retired_canvas_edit_reassert_accuracy == 1.0"

PROBE_NAMES = (
    "canvas_remove of an existing cell on a retired canvas clears its retirement marker",
    "canvas_move of an existing cell on a retired canvas clears its retirement marker",
    "canvas_resize on a retired canvas clears its retirement marker and allows a later focus",
    "canvas_clear of a non-empty retired canvas clears its retirement marker",
    "rebuild from the event log after a retired-canvas clear keeps it unretired",
    "preserved invariant: canvas_remove of an absent cell on a retired canvas leaves it retired",
    "preserved invariant: canvas_clear of an empty retired canvas leaves it retired",
    "preserved invariant: canvas_move, canvas_resize and canvas_clear on an active canvas keep their changes and stay unretired",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-canvas-edit-"))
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


def _retired_with_cell(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.canvas_set(str(root), "m", "A1", "x")
    bb.retire(str(root), "m", reason="old")


def _retired_empty(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.retire(str(root), "m", reason="old")


def _active_with_cell(root):
    bb.canvas_create(str(root), "a", grid="8x8")
    bb.canvas_set(str(root), "a", "A1", "x")


def _retired(root):
    return "m" in bb.retired_map(str(root))


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_with_cell,
               lambda r: bb.canvas_remove(str(r), "m", "A1"),
               lambda r, _res: (not _retired(r), f"retired={_retired(r)}")),
        _probe(PROBE_NAMES[1], _retired_with_cell,
               lambda r: bb.canvas_move(str(r), "m", "A1", "B2"),
               lambda r, _res: (not _retired(r), f"retired={_retired(r)}")),
        _probe(PROBE_NAMES[2], _retired_with_cell,
               lambda r: (bb.canvas_resize(str(r), "m", "10x10"),
                          bb.canvas_focus(str(r), "m")),
               lambda r, _res: (not _retired(r)
                                and bb.read_board(str(r))["hot_canvas"] == "m",
                                f"retired={_retired(r)} hot={bb.read_board(str(r))['hot_canvas']!r}")),
        _probe(PROBE_NAMES[3], _retired_with_cell,
               lambda r: bb.canvas_clear(str(r), "m"),
               lambda r, _res: (not _retired(r), f"retired={_retired(r)}")),
        _probe(PROBE_NAMES[4], lambda r: (_retired_with_cell(r),
                                          bb.canvas_clear(str(r), "m")),
               lambda r: bb.rebuild(str(r)),
               lambda r, _res: (not _retired(r), f"rebuilt retired={_retired(r)}")),
        _probe(PROBE_NAMES[5], _retired_with_cell,
               lambda r: bb.canvas_remove(str(r), "m", "ZZ"),
               lambda r, _res: (_retired(r), f"retired={_retired(r)}")),
        _probe(PROBE_NAMES[6], _retired_empty,
               lambda r: bb.canvas_clear(str(r), "m"),
               lambda r, _res: (_retired(r), f"retired={_retired(r)}")),
        _probe(PROBE_NAMES[7], _active_with_cell,
               lambda r: (bb.canvas_move(str(r), "a", "A1", "B2"),
                          bb.canvas_resize(str(r), "a", "10x10"),
                          bb.canvas_clear(str(r), "a")),
               lambda r, _res: (not _retired(r)
                                and bb.read_canvas(str(r), "a")["cells"] == {}
                                and bb.read_canvas(str(r), "a")["grid"] == [10, 10],
                                "active edits kept")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: canvas edits keep the retired marker")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = fold._reassert_key
    if _BROKEN:
        fold._reassert_key = lambda board, key: None
    try:
        results = _probes()
    finally:
        fold._reassert_key = original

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
    print(f"retired_canvas_edit_reassert_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
