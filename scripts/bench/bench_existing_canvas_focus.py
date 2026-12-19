#!/usr/bin/env python3
"""bench_existing_canvas_focus — does canvas_create focus an existing canvas?

    python3 scripts/bench/bench_existing_canvas_focus.py --samples docs/experiments/E-366/raw/samples.jsonl
    python3 scripts/bench/bench_existing_canvas_focus.py --broken   # rule-7 control

Probes:
  1. canvas_create with focus on an existing active canvas stores hot_canvas
  2. its ack reports focused true
  3. rebuild from the event log after that focus keeps hot_canvas
  4. canvas_create with focus on an existing retired canvas reasserts and focuses it
  5. preserved invariant: canvas_create with focus on a new canvas focuses it
  6. preserved invariant: canvas_create without focus on an existing canvas keeps the current focus
  7. preserved invariant: an existing canvas focused under a hot key still derives the owns edge
  8. preserved invariant: canvas_create on an existing canvas remains idempotent without duplicating the canvas

`--broken` drops the focus flag on canvas_create events whose canvas already
exists (the pre-fix fold), so focus=True is silently ignored on retrieve.

The metric is `existing_canvas_focus_accuracy`.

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

THRESHOLD = "existing_canvas_focus_accuracy == 1.0"

PROBE_NAMES = (
    "canvas_create with focus on an existing active canvas stores hot_canvas",
    "its ack reports focused true",
    "rebuild from the event log after that focus keeps hot_canvas",
    "canvas_create with focus on an existing retired canvas reasserts and focuses it",
    "preserved invariant: canvas_create with focus on a new canvas focuses it",
    "preserved invariant: canvas_create without focus on an existing canvas keeps the current focus",
    "preserved invariant: an existing canvas focused under a hot key still derives the owns edge",
    "preserved invariant: canvas_create on an existing canvas remains idempotent without duplicating the canvas",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="existing-canvas-focus-"))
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


def _existing(root):
    bb.canvas_create(str(root), "a", grid="8x8")


def _existing_retired(root):
    bb.canvas_create(str(root), "a", grid="8x8")
    bb.retire(str(root), "a", reason="old")


def _existing_with_other_focus(root):
    _existing(root)
    bb.canvas_create(str(root), "other", grid="8x8", focus=True)


def _existing_hot_key(root):
    bb.write_key(str(root), "prd.acme", "v", hot=True)
    _existing(root)


def _create_focus(root):
    return bb.canvas_create(str(root), "a", grid="8x8", focus=True)


def _create_focus_retired(root):
    return bb.canvas_create(str(root), "a", grid="8x8", focus=True)


def _create_no_focus(root):
    return bb.canvas_create(str(root), "a", grid="8x8")


def _create_new_focus(root):
    return bb.canvas_create(str(root), "new", grid="4x4", focus=True)


def _rebuild(root):
    return bb.rebuild(str(root))


def _hot_canvas(root):
    return bb.read_board(str(root))["hot_canvas"]


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _existing, _create_focus,
               lambda r, _res: (_hot_canvas(r) == "a", f"hot={_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[1], _existing, _create_focus,
               lambda r, res: (res.get("focused") is True,
                               f"focused={res.get('focused')!r}")),
        _probe(PROBE_NAMES[2], lambda r: (_existing(r), _create_focus(r)), _rebuild,
               lambda r, _res: (_hot_canvas(r) == "a", f"rebuilt hot={_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[3], _existing_retired, _create_focus_retired,
               lambda r, res: ("a" not in bb.retired_map(str(r))
                               and _hot_canvas(r) == "a"
                               and res.get("focused") is True,
                               f"retired={'a' in bb.retired_map(str(r))} hot={_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[4], lambda r: None, _create_new_focus,
               lambda r, res: (_hot_canvas(r) == "new"
                               and res.get("focused") is True,
                               f"hot={_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[5], _existing_with_other_focus, _create_no_focus,
               lambda r, _res: (_hot_canvas(r) == "other",
                                f"hot={_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[6], _existing_hot_key, _create_focus,
               lambda r, _res: (any(n["node"] == "canvas:a" and n["relation"] == "owns"
                                    for n in bb.neighbors(str(r), "prd.acme")),
                               "owns edge derived")),
        _probe(PROBE_NAMES[7], _existing, _create_no_focus,
               lambda r, _res: (list(bb.read_board(str(r))["canvases"]) == ["a"],
                                f"canvases={list(bb.read_board(str(r))['canvases'])!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: focus is dropped on existing canvases")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = bb._apply_event
    if _BROKEN:
        def _pre_fix_apply(board, ev):
            if (ev.get("event") == "canvas_create" and ev.get("focus")
                    and ev.get("name") in board.get("canvases", {})):
                ev = dict(ev, focus=False)
            return original(board, ev)
        bb._apply_event = _pre_fix_apply
    try:
        results = _probes()
    finally:
        bb._apply_event = original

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
    print(f"existing_canvas_focus_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
