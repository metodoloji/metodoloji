#!/usr/bin/env python3
"""bench_retired_canvas_alert_routing — does a no-op remove on a retired canvas route an alert?

    python3 scripts/bench/bench_retired_canvas_alert_routing.py --samples docs/experiments/E-368/raw/samples.jsonl
    python3 scripts/bench/bench_retired_canvas_alert_routing.py --broken   # rule-7 control

Probes:
  1. no-op canvas_remove on a retired canvas routes no canvas alert
  2. the canvas stays retired after that no-op and its board has no canvas alert
  3. rebuild from the event log after that no-op keeps the retired canvas and no canvas alert
  4. canvas_remove of an existing cell on a retired canvas re-asserts it and routes one canvas alert
  5. preserved invariant: canvas_remove of an existing cell on an active canvas removes it and routes one alert
  6. preserved invariant: canvas_set on a retired canvas re-asserts it and routes one canvas alert
  7. preserved invariant: canvas_set on an active canvas still routes one canvas alert
  8. preserved invariant: a canvas alert is not routed to a subscription whose channel is retired

`--broken` treats a retired canvas as live for the remove guard (the pre-fix
path), so a no-op remove routes a canvas alert for a withdrawn canvas.

The metric is `retired_canvas_alert_routing_accuracy`.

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

THRESHOLD = "retired_canvas_alert_routing_accuracy == 1.0"

PROBE_NAMES = (
    "no-op canvas_remove on a retired canvas routes no canvas alert",
    "the canvas stays retired after that no-op and its board has no canvas alert",
    "rebuild from the event log after that no-op keeps the retired canvas and no canvas alert",
    "canvas_remove of an existing cell on a retired canvas re-asserts it and routes one canvas alert",
    "preserved invariant: canvas_remove of an existing cell on an active canvas removes it and routes one alert",
    "preserved invariant: canvas_set on a retired canvas re-asserts it and routes one canvas alert",
    "preserved invariant: canvas_set on an active canvas still routes one canvas alert",
    "preserved invariant: a canvas alert is not routed to a subscription whose channel is retired",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-canvas-alert-"))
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


def _retired_with_cell_sub(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.canvas_set(str(root), "m", "A1", "x")
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")
    bb.retire(str(root), "m", reason="old")


def _active_with_cell_sub(root):
    bb.canvas_create(str(root), "a", grid="8x8")
    bb.canvas_set(str(root), "a", "A1", "x")
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")


def _retired_channel_sub(root):
    bb.canvas_create(str(root), "a", grid="8x8")
    bb.canvas_set(str(root), "a", "A1", "x")
    bb.subscribe(str(root), "w", "canvas:*", channel="notes")
    bb.retire(str(root), "notes", reason="stop")


def _canvas_alerts(root):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == "notes" and a.get("kind") == "canvas"]


def _noop_remove(root):
    return bb.canvas_remove(str(root), "m", "ZZ")


def _real_remove(root, name):
    return bb.canvas_remove(str(root), name, "A1")


def _set_cell(root, name):
    return bb.canvas_set(str(root), name, "B2", "y")


def _is_retired(root):
    return "m" in bb.retired_map(str(root))


def _rebuild(root):
    return bb.rebuild(str(root))


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_with_cell_sub, _noop_remove,
               lambda r, _res: (_canvas_alerts(r) == [],
                                f"canvas alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[1], _retired_with_cell_sub, _noop_remove,
               lambda r, _res: (_is_retired(r) and _canvas_alerts(r) == [],
                                f"retired={_is_retired(r)} alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[2], _retired_with_cell_sub,
               lambda r: (_noop_remove(r), _rebuild(r)),
               lambda r, _res: (_is_retired(r) and _canvas_alerts(r) == [],
                                f"rebuilt retired={_is_retired(r)} alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[3], _retired_with_cell_sub,
               lambda r: _real_remove(r, "m"),
               lambda r, _res: (not _is_retired(r) and len(_canvas_alerts(r)) == 1,
                                f"retired={_is_retired(r)} alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[4], _active_with_cell_sub,
               lambda r: _real_remove(r, "a"),
               lambda r, _res: (bb.read_canvas(str(r), "a")["cells"] == {}
                                and len(_canvas_alerts(r)) == 1,
                                f"alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[5], _retired_with_cell_sub,
               lambda r: _set_cell(r, "m"),
               lambda r, _res: (not _is_retired(r) and len(_canvas_alerts(r)) == 1,
                                f"retired={_is_retired(r)} alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[6], _active_with_cell_sub,
               lambda r: _set_cell(r, "a"),
               lambda r, _res: (len(_canvas_alerts(r)) == 1,
                                f"alerts={len(_canvas_alerts(r))}")),
        _probe(PROBE_NAMES[7], _retired_channel_sub,
               lambda r: _real_remove(r, "a"),
               lambda r, _res: (_canvas_alerts(r) == [],
                                f"alerts={len(_canvas_alerts(r))}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: no-op remove routes an alert")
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
    print(f"retired_canvas_alert_routing_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
