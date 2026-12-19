#!/usr/bin/env python3
"""bench_dangling_focus_fold — does a dangling focus event stay in replay only?

    python3 scripts/bench/bench_dangling_focus_fold.py --samples docs/experiments/E-372/raw/samples.jsonl
    python3 scripts/bench/bench_dangling_focus_fold.py --broken   # rule-7 control

Probes:
  1. set_hot on a missing key stores no hot focus on the board
  2. doctor reports the board in sync and no drift warning after set_hot on a missing key
  3. rebuild after that set_hot keeps hot null and in sync
  4. canvas_focus on a missing canvas stores no hot_canvas
  5. doctor reports the board in sync after canvas_focus on a missing canvas
  6. preserved invariant: set_hot on an active key stores hot and stays in sync across rebuild
  7. preserved invariant: canvas_focus on an active canvas stores hot_canvas and stays in sync across rebuild
  8. preserved invariant: focus clear and retired target refusal still leave no focus and in sync

`--broken` disables the existence check in the focus folds (the pre-fix path),
so a dangling focus event replays to a hot target the live snapshot clears and
doctor reports drift.

The metric is `dangling_focus_fold_accuracy`.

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

THRESHOLD = "dangling_focus_fold_accuracy == 1.0"

PROBE_NAMES = (
    "set_hot on a missing key stores no hot focus on the board",
    "doctor reports the board in sync and no drift warning after set_hot on a missing key",
    "rebuild after that set_hot keeps hot null and in sync",
    "canvas_focus on a missing canvas stores no hot_canvas",
    "doctor reports the board in sync after canvas_focus on a missing canvas",
    "preserved invariant: set_hot on an active key stores hot and stays in sync across rebuild",
    "preserved invariant: canvas_focus on an active canvas stores hot_canvas and stays in sync across rebuild",
    "preserved invariant: focus clear and retired target refusal still leave no focus and in sync",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="dangling-focus-"))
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


def _with_key(root):
    bb.write_key(str(root), "a", "v")


def _with_canvas(root):
    bb.canvas_create(str(root), "a", grid="8x8")


def _with_retired_key(root):
    bb.write_key(str(root), "done", "v")
    bb.retire(str(root), "done", reason="old")


def _with_retired_canvas(root):
    bb.canvas_create(str(root), "done", grid="8x8")
    bb.retire(str(root), "done", reason="old")


def _hot(root):
    return bb.read_board(str(root))["hot"]


def _hot_canvas(root):
    return bb.read_board(str(root))["hot_canvas"]


def _drift(root):
    return bb.doctor(str(root))["checks"]["drift"]


def _drift_warned(root):
    return any("drifts from the event stream" in w
               for w in bb.doctor(str(root))["warnings"])


def _set_hot_missing(root):
    return bb.set_hot(str(root), "ghost")


def _focus_missing(root):
    return bb.canvas_focus(str(root), "ghost")


def _set_hot_active(root):
    return bb.set_hot(str(root), "a")


def _focus_active(root):
    return bb.canvas_focus(str(root), "a")


def _clear_and_retired(root):
    bb.set_hot(str(root), "a")
    bb.set_hot(str(root), None)
    bb.retire(str(root), "done", reason="old")
    bb.set_hot(str(root), "done")


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _with_key, _set_hot_missing,
               lambda r, _res: (_hot(r) is None, f"hot={_hot(r)!r}")),
        _probe(PROBE_NAMES[1], _with_key, _set_hot_missing,
               lambda r, _res: (_drift(r)["in_sync"] is True
                                and not _drift_warned(r),
                                f"in_sync={_drift(r)['in_sync']} warned={_drift_warned(r)}")),
        _probe(PROBE_NAMES[2], _with_key,
               lambda r: (_set_hot_missing(r), bb.rebuild(str(r))),
               lambda r, _res: (_hot(r) is None and _drift(r)["in_sync"] is True,
                                f"rebuilt hot={_hot(r)!r} in_sync={_drift(r)['in_sync']}")),
        _probe(PROBE_NAMES[3], _with_canvas, _focus_missing,
               lambda r, _res: (_hot_canvas(r) is None,
                                f"hot_canvas={_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[4], _with_canvas, _focus_missing,
               lambda r, _res: (_drift(r)["in_sync"] is True,
                                f"in_sync={_drift(r)['in_sync']}")),
        _probe(PROBE_NAMES[5], _with_key,
               lambda r: (_set_hot_active(r), bb.rebuild(str(r))),
               lambda r, _res: (_hot(r) == "a" and _drift(r)["in_sync"] is True,
                                f"rebuilt hot={_hot(r)!r} in_sync={_drift(r)['in_sync']}")),
        _probe(PROBE_NAMES[6], _with_canvas,
               lambda r: (_focus_active(r), bb.rebuild(str(r))),
               lambda r, _res: (_hot_canvas(r) == "a"
                                and _drift(r)["in_sync"] is True,
                                f"rebuilt hot_canvas={_hot_canvas(r)!r} in_sync={_drift(r)['in_sync']}")),
        _probe(PROBE_NAMES[7], _with_retired_key, _clear_and_retired,
               lambda r, _res: (_hot(r) is None and _drift(r)["in_sync"] is True,
                                f"hot={_hot(r)!r} in_sync={_drift(r)['in_sync']}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: dangling focus stays in replay")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_apply = bb._apply_event
    if _BROKEN:
        def _pre_fix_apply(board, ev):
            kind = ev.get("event")
            if kind == "hot" and ev.get("key"):
                key = str(ev["key"])[:200]
                board["hot"] = (key if key not in (board.get("retired") or {})
                                else None)
                return
            if kind == "canvas_focus" and ev.get("name"):
                name = str(ev["name"])[:bb.MAX_CANVAS_NAME]
                board["hot_canvas"] = (name if name not in (board.get("retired") or {})
                                       else None)
                return
            original_apply(board, ev)
        bb._apply_event = _pre_fix_apply
    try:
        results = _probes()
    finally:
        bb._apply_event = original_apply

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
    print(f"dangling_focus_fold_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
