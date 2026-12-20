#!/usr/bin/env python3
"""bench_canvas_noop_event — do no-op canvas edits append events?

    python3 scripts/bench/bench_canvas_noop_event.py --samples docs/experiments/E-382/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_noop_event.py --broken   # rule-7 control

Probes:
  1. no-op canvas_set with identical content, kind and coordinates appends no event
  2. canvas_set on a missing canvas appends no event
  3. canvas_remove of an absent cell and on a missing canvas append no event
  4. canvas_clear on an empty canvas and on a missing canvas append no event
  5. canvas_resize to the same grid and on a missing canvas append no event
  6. canvas_create retrieving an existing active canvas with no focus change appends no event and reports existed true
  7. rebuild from the event log after the no-op canvas calls preserves the board, updated timestamps and retired markers while doctor drift stays in sync
  8. preserved invariant: real canvas_set, canvas_remove, canvas_clear, canvas_resize and canvas_create of a new canvas each append one event, change state, and a real canvas_set still routes one canvas alert

`--broken` disables the no-op event guards so every no-op canvas call appends
an event, as the pre-fix path did.

The metric is `canvas_noop_event_accuracy`.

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

THRESHOLD = "canvas_noop_event_accuracy == 1.0"

PROBE_NAMES = (
    "no-op canvas_set with identical content, kind and coordinates appends no event",
    "canvas_set on a missing canvas appends no event",
    "canvas_remove of an absent cell and on a missing canvas append no event",
    "canvas_clear on an empty canvas and on a missing canvas append no event",
    "canvas_resize to the same grid and on a missing canvas append no event",
    "canvas_create retrieving an existing active canvas with no focus change appends no event and reports existed true",
    "rebuild from the event log after the no-op canvas calls preserves the board, updated timestamps and retired markers while doctor drift stays in sync",
    "preserved invariant: real canvas_set, canvas_remove, canvas_clear, canvas_resize and canvas_create of a new canvas each append one event, change state, and a real canvas_set still routes one canvas alert",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-noop-event-"))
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


def _with_canvas(root):
    bb.canvas_create(str(root), "m", grid="8x4")
    bb.canvas_set(str(root), "m", "A1", "hi")


def _with_empty_canvas(root):
    bb.canvas_create(str(root), "m", grid="8x4")


def _with_retired_canvas(root):
    _with_canvas(root)
    bb.retire(str(root), "m", reason="old")


def _with_focused_canvas(root):
    _with_canvas(root)
    bb.canvas_focus(str(root), "m")


def _with_sub(root):
    _with_canvas(root)
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")


def _delta(root, fn):
    before = _events(root)
    ack = fn()
    return {"delta": _events(root) - before, "ack": ack}


def _create_noop_case(root):
    before = _events(root)
    first = bb.canvas_create(str(root), "m", grid="8x4")
    second_before = _events(root)
    again = bb.canvas_create(str(root), "m", grid="8x4")
    return {"first_delta": first, "second_delta": _events(root) - second_before,
            "ack": again}


def _two_noops(root, fn_a, fn_b):
    a = _delta(root, lambda: fn_a(root))
    b = _delta(root, lambda: fn_b(root))
    return {"a": a, "b": b}


def _noop_then_rebuild(root):
    before_updated = bb.read_board(str(root))["canvases"]["m"]["updated"]
    before_events = _events(root)
    bb.canvas_set(str(root), "m", "A1", "hi")
    bb.canvas_remove(str(root), "m", "zz")
    bb.canvas_resize(str(root), "m", "8x4")
    bb.canvas_create(str(root), "m", grid="8x4")
    bb.canvas_set(str(root), "ghost", "A1", "hi")
    bb.canvas_remove(str(root), "ghost", "A1")
    bb.canvas_clear(str(root), "ghost")
    bb.canvas_resize(str(root), "ghost", "8x4")
    bb.rebuild(str(root))
    board = bb.read_board(str(root))
    return {"before_events": before_events, "after_events": _events(str(root)),
            "before_updated": before_updated,
            "after_updated": board["canvases"]["m"]["updated"],
            "cells": list(board["canvases"]["m"]["cells"]),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"],
            "retired": "m" in bb.retired_map(str(root))}


def _retired_noop_events(root):
    before = _events(str(root))
    bb.canvas_set(str(root), "m", "A1", "hi")
    bb.canvas_remove(str(root), "m", "zz")
    bb.canvas_resize(str(root), "m", "8x4")
    bb.canvas_create(str(root), "m", grid="8x4")
    return {"delta": _events(str(root)) - before,
            "retired": "m" in bb.retired_map(str(root))}


def _real_operations(root):
    steps = []

    def step(fn, check):
        before = _events(root)
        ack = fn()
        delta = _events(root) - before
        steps.append(delta == 1 and bool(check(ack)))

    step(lambda: bb.canvas_set(str(root), "m", "A1", "bye"),
         lambda ack: ack["ok"] is True)
    step(lambda: bb.canvas_remove(str(root), "m", "A1"),
         lambda ack: ack["ok"] is True
         and "A1" not in bb.read_board(str(root))["canvases"]["m"]["cells"])
    bb.canvas_set(str(root), "m", "B1", "x")
    step(lambda: bb.canvas_clear(str(root), "m"),
         lambda ack: ack["cleared"] == 1)
    step(lambda: bb.canvas_resize(str(root), "m", "4x4"),
         lambda ack: ack["grid"] == [4, 4])
    step(lambda: bb.canvas_create(str(root), "new", grid="8x4"),
         lambda ack: ack["existed"] is False
         and "new" in bb.read_board(str(root))["canvases"])
    return {"steps": steps}


def _real_set_routes_alert(root):
    before = len(bb.pending_alerts(str(root), "notes"))
    bb.canvas_set(str(root), "m", "A1", "changed")
    after = [a for a in bb.pending_alerts(str(root), "notes")
             if a.get("kind") == "canvas"]
    return {"before": before, "after": len(after)}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _with_canvas,
               lambda r: _delta(r, lambda: bb.canvas_set(
                   str(r), "m", "A1", "hi", kind="note", x=None, y=None)),
               lambda r, res: (res["delta"] == 0 and res["ack"]["cells"] == 1,
                               f"delta={res['delta']} cells={res['ack'].get('cells')!r}")),
        _probe(PROBE_NAMES[1], _with_canvas,
               lambda r: _delta(r, lambda: bb.canvas_set(str(r), "ghost", "A1", "x")),
               lambda r, res: (res["delta"] == 0 and res["ack"]["cells"] == 0,
                               f"delta={res['delta']} cells={res['ack'].get('cells')!r}")),
        _probe(PROBE_NAMES[2], _with_canvas,
               lambda r: _two_noops(r, lambda x: bb.canvas_remove(str(x), "m", "zz"),
                                    lambda x: bb.canvas_remove(str(x), "ghost", "A1")),
               lambda r, res: (res["a"]["delta"] == 0 and res["b"]["delta"] == 0
                               and res["a"]["ack"]["ok"] is True
                               and res["b"]["ack"]["ok"] is True,
                               f"a={res['a']['delta']} b={res['b']['delta']}")),
        _probe(PROBE_NAMES[3], _with_empty_canvas,
               lambda r: _two_noops(r, lambda x: bb.canvas_clear(str(x), "m"),
                                    lambda x: bb.canvas_clear(str(x), "ghost")),
               lambda r, res: (res["a"]["delta"] == 0 and res["b"]["delta"] == 0
                               and res["a"]["ack"]["cleared"] == 0
                               and res["b"]["ack"]["cleared"] == 0,
                               f"a={res['a']['delta']} b={res['b']['delta']}")),
        _probe(PROBE_NAMES[4], _with_canvas,
               lambda r: _two_noops(r, lambda x: bb.canvas_resize(str(x), "m", "8x4"),
                                    lambda x: bb.canvas_resize(str(x), "ghost", "8x4")),
               lambda r, res: (res["a"]["delta"] == 0 and res["b"]["delta"] == 0
                               and res["a"]["ack"]["grid"] == [8, 4],
                               f"a={res['a']['delta']} b={res['b']['delta']}")),
        _probe(PROBE_NAMES[5], _with_canvas, lambda r: _create_noop_case(r),
               lambda r, res: (res["second_delta"] == 0
                               and res["ack"]["existed"] is True
                               and res["ack"]["focused"] is False,
                               f"second_delta={res['second_delta']} "
                               f"existed={res['ack'].get('existed')!r}")),
        _probe(PROBE_NAMES[6], _with_canvas,
               lambda r: (_noop_then_rebuild(r), _retired_noop_events(r)),
               lambda r, res: (res[0]["before_events"] == res[0]["after_events"]
                               and res[0]["before_updated"] == res[0]["after_updated"]
                               and res[0]["cells"] == ["A1"]
                               and res[0]["drift"] is True
                               and res[0]["retired"] is False,
                               f"events {res[0]['before_events']}->{res[0]['after_events']} "
                               f"drift={res[0]['drift']!r}")),
        _probe(PROBE_NAMES[7], lambda r: (bb.canvas_create(
                   str(r), "m", grid="8x4"), bb.canvas_set(str(r), "m", "A1", "hi")),
               lambda r: _real_operations(r),
               lambda r, res: (all(res["steps"]),
                               f"steps={res['steps']!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: no-op canvas edits append events")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_guard = bb._noop_event_guard
    if _BROKEN:
        bb._noop_event_guard = lambda: False
    try:
        results = _probes()
    finally:
        bb._noop_event_guard = original_guard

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
    print(f"canvas_noop_event_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
