#!/usr/bin/env python3
"""bench_retired_canvas_feed — does a retired canvas still receive the live watch feed?

    python3 scripts/bench/bench_retired_canvas_feed.py --samples docs/experiments/E-364/raw/samples.jsonl
    python3 scripts/bench/bench_retired_canvas_feed.py --broken   # rule-7 control

Probes:
  1. touch on a path watched by a retired canvas writes no auto cell
  2. touch ack does not list the retired canvas as touched
  3. touch on a path watched by a retired canvas routes no canvas alert
  4. rebuild from the event log after a touch keeps the retired canvas cell-free
  5. canvas_watch on a retired canvas is refused and adds no watch
  6. preserved invariant: touch on a path watched by an active canvas writes the auto cell and lists it touched
  7. preserved invariant: canvas_watch on an active canvas registers the watch
  8. preserved invariant: an active watched canvas still routes its canvas alert

`--broken` disables the retired-canvas feed guard (the pre-fix path), so
touches land as auto cells in a retired canvas, route live alerts for it and
canvas_watch accepts new watches on it.

The metric is `retired_canvas_feed_accuracy`.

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

THRESHOLD = "retired_canvas_feed_accuracy == 1.0"

PROBE_NAMES = (
    "touch on a path watched by a retired canvas writes no auto cell",
    "touch ack does not list the retired canvas as touched",
    "touch on a path watched by a retired canvas routes no canvas alert",
    "rebuild from the event log after a touch keeps the retired canvas cell-free",
    "canvas_watch on a retired canvas is refused and adds no watch",
    "preserved invariant: touch on a path watched by an active canvas writes the auto cell and lists it touched",
    "preserved invariant: canvas_watch on an active canvas registers the watch",
    "preserved invariant: an active watched canvas still routes its canvas alert",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-canvas-feed-"))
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


def _retired_watched(root):
    bb.canvas_create(str(root), "m")
    bb.canvas_watch(str(root), "m", "src/")
    bb.retire(str(root), "m", reason="done")


def _retired_watched_sub(root):
    _retired_watched(root)
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")


def _active_watched(root):
    bb.canvas_create(str(root), "a")
    bb.canvas_watch(str(root), "a", "src/")


def _active_watched_sub(root):
    _active_watched(root)
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")


def _retired_canvas(root):
    bb.canvas_create(str(root), "m")
    bb.retire(str(root), "m", reason="done")


def _touch(root):
    return bb.canvas_touch(str(root), "src/a.py")


def _watch_retired(root):
    return bb.canvas_watch(str(root), "m", "lib/")


def _watch_active(root):
    return bb.canvas_watch(str(root), "a", "lib/")


def _rebuild(root):
    return bb.rebuild(str(root))


def _canvas_cells(root, name):
    return bb.read_canvas(str(root), name)["cells"]


def _canvas_alerts(root):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == "notes"]


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_watched, _touch,
               lambda r, _res: (_canvas_cells(r, "m") == {},
                                f"cells={len(_canvas_cells(r, 'm'))}")),
        _probe(PROBE_NAMES[1], _retired_watched, _touch,
               lambda r, res: ("m" not in (res.get("canvases") or []),
                               f"canvases={res.get('canvases')!r}")),
        _probe(PROBE_NAMES[2], _retired_watched_sub, _touch,
               lambda r, _res: (_canvas_alerts(r) == [],
                                f"alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[3], _retired_watched, lambda r: (_touch(r), _rebuild(r)),
               lambda r, _res: (_canvas_cells(r, "m") == {},
                                f"rebuilt cells={len(_canvas_cells(r, 'm'))}")),
        _probe(PROBE_NAMES[4], _retired_canvas, _watch_retired,
               lambda r, res: (res.get("ok") is False
                               and bb.read_canvas(str(r), "m").get("watch") == [],
                               f"ok={res.get('ok')!r}")),
        _probe(PROBE_NAMES[5], _active_watched, _touch,
               lambda r, res: ("src/a.py" in _canvas_cells(r, "a")
                               and "a" in (res.get("canvases") or []),
                               f"cells={len(_canvas_cells(r, 'a'))}")),
        _probe(PROBE_NAMES[6], _active_watched, _watch_active,
               lambda r, res: (res.get("ok") is True
                               and "lib/" in (res.get("watch") or []),
                               f"watch={res.get('watch')!r}")),
        _probe(PROBE_NAMES[7], _active_watched_sub, _touch,
               lambda r, _res: (len(_canvas_alerts(r)) == 1,
                                f"alerts={len(_canvas_alerts(r))}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: retired canvas still receives the feed")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = bb._retired_node
    if _BROKEN:
        bb._retired_node = lambda board, node: (
            node if (not node.startswith("canvas:")
                     and node in (board.get("retired") or {})) else None)
    try:
        results = _probes()
    finally:
        bb._retired_node = original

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
    print(f"retired_canvas_feed_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
