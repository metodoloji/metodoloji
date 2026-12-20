#!/usr/bin/env python3
"""bench_noop_event_log — do no-op mutations append events?

    python3 scripts/bench/bench_noop_event_log.py --samples docs/experiments/E-381/raw/samples.jsonl
    python3 scripts/bench/bench_noop_event_log.py --broken   # rule-7 control

Probes:
  1. repeating an identical subscribe triple appends no event and reports created false
  2. unsubscribing an absent watch appends no event and reports removed 0
  3. unlinking an absent edge appends no event and reports removed 0
  4. focusing an already focused canvas and clearing an unfocused one append no event
  5. watching an already watched path and unwatching an absent path append no event
  6. moving a cell to itself or from a missing cell reports moved false and appends no event
  7. rebuild from the event log after the no-op calls preserves the board and doctor drift stays in sync
  8. preserved invariant: real subscribe, unsubscribe, link, unlink, canvas_focus, canvas_watch, canvas_unwatch and canvas_move each append one event and change state

`--broken` disables the no-op event guards so every no-op mutation appends an
event (and a self-move reports moved true), as the pre-fix path did.

The metric is `noop_event_log_accuracy`.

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

THRESHOLD = "noop_event_log_accuracy == 1.0"

PROBE_NAMES = (
    "repeating an identical subscribe triple appends no event and reports created false",
    "unsubscribing an absent watch appends no event and reports removed 0",
    "unlinking an absent edge appends no event and reports removed 0",
    "focusing an already focused canvas and clearing an unfocused one append no event",
    "watching an already watched path and unwatching an absent path append no event",
    "moving a cell to itself or from a missing cell reports moved false and appends no event",
    "rebuild from the event log after the no-op calls preserves the board and doctor drift stays in sync",
    "preserved invariant: real subscribe, unsubscribe, link, unlink, canvas_focus, canvas_watch, canvas_unwatch and canvas_move each append one event and change state",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="noop-event-log-"))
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


def _with_sub(root):
    bb.subscribe(str(root), "w", "notes.*", channel="notes")


def _with_link(root):
    bb.write_key(str(root), "a", "v")
    bb.write_key(str(root), "b", "v")
    bb.link(str(root), "a", "b", "relates")


def _with_focus(root):
    bb.canvas_create(str(root), "m", grid="8x4")
    bb.canvas_focus(str(root), "m")


def _with_watch(root):
    bb.canvas_create(str(root), "m", grid="8x4")
    bb.canvas_watch(str(root), "m", "docs/")


def _with_cell(root):
    bb.canvas_create(str(root), "m", grid="8x4")
    bb.canvas_set(str(root), "m", "A1", "hi")


def _with_board(root):
    _with_link(root)
    _with_sub(root)
    _with_focus(root)
    _with_watch(root)
    bb.canvas_set(str(root), "m", "A1", "hi")


def _run_no_ops(root):
    bb.subscribe(str(root), "w", "notes.*", channel="notes")
    bb.unsubscribe(str(root), "w", "absent.*")
    bb.unlink(str(root), "a", "missing")
    bb.canvas_focus(str(root), "m")
    bb.canvas_watch(str(root), "m", "docs/")
    bb.canvas_watch(str(root), "m", "other/", remove=True)
    bb.canvas_move(str(root), "m", "A1", "A1")
    bb.canvas_move(str(root), "m", "zz", "B2")


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _with_sub,
               lambda r: _delta_call(r, lambda: bb.subscribe(
                   str(r), "w", "notes.*", channel="notes")),
               lambda r, res: (res["delta"] == 0 and res["ack"]["created"] is False,
                               f"delta={res['delta']} created={res['ack'].get('created')!r}")),
        _probe(PROBE_NAMES[1], _with_sub,
               lambda r: _delta_call(r, lambda: bb.unsubscribe(
                   str(r), "w", "absent.*")),
               lambda r, res: (res["delta"] == 0 and res["ack"]["removed"] == 0,
                               f"delta={res['delta']} removed={res['ack'].get('removed')!r}")),
        _probe(PROBE_NAMES[2], _with_link,
               lambda r: _delta_call(r, lambda: bb.unlink(str(r), "a", "missing")),
               lambda r, res: (res["delta"] == 0 and res["ack"]["removed"] == 0,
                               f"delta={res['delta']} removed={res['ack'].get('removed')!r}")),
        _probe(PROBE_NAMES[3], _with_focus,
               lambda r: _focus_cycle(r),
               lambda r, res: (res["same_delta"] == 0 and res["clear_delta"] == 0
                               and res["hot_after_same"] == "m"
                               and res["hot_after_clear"] is None,
                               f"same_delta={res['same_delta']} clear_delta={res['clear_delta']}")),
        _probe(PROBE_NAMES[4], _with_watch,
               lambda r: _watch_cycle(r),
               lambda r, res: (res["dup_delta"] == 0 and res["absent_delta"] == 0
                               and res["watch"] == ["docs/"],
                               f"dup={res['dup_delta']} absent={res['absent_delta']} "
                               f"watch={res['watch']!r}")),
        _probe(PROBE_NAMES[5], _with_cell,
               lambda r: _move_cycle(r),
               lambda r, res: (res["self_delta"] == 0 and res["missing_delta"] == 0
                               and res["self_ack"]["moved"] is False
                               and res["missing_ack"]["moved"] is False
                               and list(bb.read_board(str(r))["canvases"]["m"]["cells"]) == ["A1"],
                               f"self={res['self_delta']}/{res['self_ack'].get('moved')!r} "
                               f"missing={res['missing_delta']}/{res['missing_ack'].get('moved')!r}")),
        _probe(PROBE_NAMES[6], _with_board,
               lambda r: _noop_then_rebuild(r),
               lambda r, res: (res["before"] == res["after"]
                               and res["hot_canvas"] == "m"
                               and "A1" in res["cells"]
                               and bb.doctor(str(r))["checks"]["drift"]["in_sync"] is True,
                               f"events {res['before']}->{res['after']} "
                               f"hot_canvas={res['hot_canvas']!r} cells={res['cells']!r}")),
        _probe(PROBE_NAMES[7], lambda r: None, lambda r: _real_operations(r),
               lambda r, res: (all(res["steps"]),
                               f"steps={res['steps']!r}")),
    ]


def _delta_call(root, fn):
    before = _events(root)
    ack = fn()
    return {"delta": _events(root) - before, "ack": ack}


def _focus_cycle(root):
    before = _events(root)
    ack = bb.canvas_focus(str(root), "m")
    same_delta = _events(root) - before
    hot_after_same = ack.get("hot_canvas")
    before = _events(root)
    ack = bb.canvas_focus(str(root), None)
    clear_first = _events(root) - before
    before = _events(root)
    bb.canvas_focus(str(root), None)
    clear_delta = _events(root) - before
    return {"same_delta": same_delta, "clear_delta": clear_delta,
            "clear_first": clear_first, "hot_after_same": hot_after_same,
            "hot_after_clear": ack.get("hot_canvas")}


def _watch_cycle(root):
    before = _events(root)
    bb.canvas_watch(str(root), "m", "docs/")
    dup_delta = _events(root) - before
    before = _events(root)
    bb.canvas_watch(str(root), "m", "other/", remove=True)
    absent_delta = _events(root) - before
    return {"dup_delta": dup_delta, "absent_delta": absent_delta,
            "watch": list(bb.read_board(str(root))["canvases"]["m"]["watch"])}


def _move_cycle(root):
    before = _events(root)
    self_ack = bb.canvas_move(str(root), "m", "A1", "A1")
    self_delta = _events(root) - before
    before = _events(root)
    missing_ack = bb.canvas_move(str(root), "m", "zz", "B2")
    missing_delta = _events(root) - before
    return {"self_delta": self_delta, "missing_delta": missing_delta,
            "self_ack": self_ack, "missing_ack": missing_ack}


def _noop_then_rebuild(root):
    before = _events(root)
    board_before = bb.read_board(str(root))
    _run_no_ops(root)
    bb.rebuild(str(root))
    board = bb.read_board(str(root))
    return {
        "before": before,
        "after": _events(root),
        "hot_canvas": board.get("hot_canvas"),
        "cells": list(board["canvases"]["m"]["cells"]),
        "board_equal": board.get("links") == board_before.get("links")
        and board.get("subscriptions") == board_before.get("subscriptions"),
    }


def _real_operations(root):
    steps = []

    def step(fn, check):
        before = _events(root)
        ack = fn()
        delta = _events(root) - before
        steps.append(delta == 1 and bool(check(ack)))

    step(lambda: bb.subscribe(str(root), "w", "notes.*", channel="notes"),
         lambda ack: ack["created"] is True)
    step(lambda: bb.unsubscribe(str(root), "w", "notes.*"),
         lambda ack: ack["removed"] == 1)
    bb.write_key(str(root), "a", "v")
    bb.write_key(str(root), "b", "v")
    step(lambda: bb.link(str(root), "a", "b", "relates"),
         lambda ack: ack["ok"] is True)
    step(lambda: bb.unlink(str(root), "a", "b"),
         lambda ack: ack["removed"] == 1)
    bb.canvas_create(str(root), "m", grid="8x4")
    step(lambda: bb.canvas_focus(str(root), "m"),
         lambda ack: ack["hot_canvas"] == "m")
    step(lambda: bb.canvas_watch(str(root), "m", "docs/"),
         lambda ack: ack["watch"] == ["docs/"])
    step(lambda: bb.canvas_watch(str(root), "m", "docs/", remove=True),
         lambda ack: ack["watch"] == [])
    bb.canvas_set(str(root), "m", "A1", "hi")
    step(lambda: bb.canvas_move(str(root), "m", "A1", "B2"),
         lambda ack: ack["moved"] is True
         and "B2" in bb.read_board(str(root))["canvases"]["m"]["cells"])
    return {"steps": steps}


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: no-op mutations append events")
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
    print(f"noop_event_log_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
