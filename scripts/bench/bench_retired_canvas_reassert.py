#!/usr/bin/env python3
"""bench_retired_canvas_reassert — do canvas writes re-assert a retired canvas?

    python3 scripts/bench/bench_retired_canvas_reassert.py --samples docs/experiments/E-362/raw/samples.jsonl
    python3 scripts/bench/bench_retired_canvas_reassert.py --broken   # rule-7 control

Probes:
  1. canvas_create on a retired canvas clears its retirement marker
  2. canvas_create on a retired canvas makes it focusable via canvas_focus
  3. rebuild from the event log after that re-assertion keeps focus and clears the marker
  4. canvas_set on a retired canvas clears its retirement marker and keeps the cell
  5. canvas_set on a retired canvas allows a later focus
  6. preserved invariant: canvas_set on an active canvas keeps the cell and stays unretired
  7. preserved invariant: canvas_create on an active canvas does not retire it
  8. preserved invariant: an untouched retired canvas stays retired and unfocused

`--broken` disables the canvas-write re-assertion (the pre-fix fold), so the
retired marker stays and focus is silently refused.

The metric is `retired_canvas_reassert_accuracy`.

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

THRESHOLD = "retired_canvas_reassert_accuracy == 1.0"

PROBE_NAMES = (
    "canvas_create on a retired canvas clears its retirement marker",
    "canvas_create on a retired canvas makes it focusable via canvas_focus",
    "rebuild from the event log after that re-assertion keeps focus and clears the marker",
    "canvas_set on a retired canvas clears its retirement marker and keeps the cell",
    "canvas_set on a retired canvas allows a later focus",
    "preserved invariant: canvas_set on an active canvas keeps the cell and stays unretired",
    "preserved invariant: canvas_create on an active canvas does not retire it",
    "preserved invariant: an untouched retired canvas stays retired and unfocused",
)

_BROKEN = False


def _retired_canvas(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.retire(str(root), "m", reason="old")


def _active_canvas(root):
    bb.canvas_create(str(root), "a", grid="8x8")


def _create_retired(root):
    _retired_canvas(root)
    return bb.canvas_create(str(root), "m", grid="8x8")


def _create_retired_then_focus(root):
    _retired_canvas(root)
    bb.canvas_create(str(root), "m", grid="8x8")
    return bb.canvas_focus(str(root), "m")


def _set_retired(root):
    _retired_canvas(root)
    return bb.canvas_set(str(root), "m", "A1", "x")


def _set_retired_then_focus(root):
    _set_retired(root)
    return bb.canvas_focus(str(root), "m")


def _read(root):
    return bb.read_board(str(root))


def _rebuild(root):
    return bb.rebuild(str(root))


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_canvas, lambda r: _create_retired(r),
               lambda r, _res: ("m" not in bb.retired_map(str(r)),
                                f"retired={'m' in bb.retired_map(str(r))}")),
        _probe(PROBE_NAMES[1], _retired_canvas, lambda r: _create_retired_then_focus(r),
               lambda r, _res: ("m" not in bb.retired_map(str(r))
                                and bb.read_board(str(r))["hot_canvas"] == "m",
                                f"hot={bb.read_board(str(r))['hot_canvas']!r}")),
        _probe(PROBE_NAMES[2], lambda r: (_retired_canvas(r), _create_retired_then_focus(r)),
               lambda r: _rebuild(r),
               lambda r, _res: ("m" not in bb.retired_map(str(r))
                                and bb.read_board(str(r))["hot_canvas"] == "m",
                                f"retired={'m' in bb.retired_map(str(r))}")),
        _probe(PROBE_NAMES[3], _retired_canvas, lambda r: _set_retired(r),
               lambda r, _res: ("m" not in bb.retired_map(str(r))
                                and "A1" in bb.read_canvas(str(r), "m")["cells"],
                                f"retired={'m' in bb.retired_map(str(r))}")),
        _probe(PROBE_NAMES[4], _retired_canvas, lambda r: _set_retired_then_focus(r),
               lambda r, _res: (bb.read_board(str(r))["hot_canvas"] == "m",
                                f"hot={bb.read_board(str(r))['hot_canvas']!r}")),
        _probe(PROBE_NAMES[5], _active_canvas,
               lambda r: bb.canvas_set(str(r), "a", "A1", "x"),
               lambda r, _res: ("a" not in bb.retired_map(str(r))
                                and "A1" in bb.read_canvas(str(r), "a")["cells"],
                                "active cell kept")),
        _probe(PROBE_NAMES[6], _active_canvas,
               lambda r: bb.canvas_create(str(r), "a", grid="8x8"),
               lambda r, _res: ("a" not in bb.retired_map(str(r))
                                and "a" in bb.read_board(str(r))["canvases"],
                                "active created")),
        _probe(PROBE_NAMES[7], _retired_canvas, lambda r: None,
               lambda r, _res: ("m" in bb.retired_map(str(r))
                                and bb.read_board(str(r))["hot_canvas"] is None,
                                "untouched retired stays retired")),
    ]


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-canvas-reassert-"))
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


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: canvas writes leave the retired marker")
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
    print(f"retired_canvas_reassert_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
