#!/usr/bin/env python3
"""bench_retired_hot_canvas — can a retired canvas stay or become hot_canvas?

    python3 scripts/bench/bench_retired_hot_canvas.py --samples docs/experiments/E-361/raw/samples.jsonl
    python3 scripts/bench/bench_retired_hot_canvas.py --broken   # rule-7 control

Probes:
  1. retiring the focused canvas clears stored hot_canvas
  2. canvas_focus on a retired canvas leaves stored hot_canvas empty
  3. rebuild from the event log after retiring then focusing keeps hot_canvas empty
  4. read_board repairs a legacy snapshot naming a retired hot_canvas
  5. canvas_focus on a retired canvas clears a previously hot active canvas
  6. preserved invariant: focusing an active canvas sets stored hot_canvas and read_canvas focused
  7. preserved invariant: canvas_create with focus on a new active canvas sets hot_canvas
  8. preserved invariant: compact_context and doctor report no hot_canvas after the focused canvas is retired

`--broken` disables the retired-canvas guard (the pre-fix fold), so a retired
canvas stays hot and canvas_focus on it stores it as focus.

The metric is `retired_hot_canvas_accuracy`.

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

THRESHOLD = "retired_hot_canvas_accuracy == 1.0"

PROBE_NAMES = (
    "retiring the focused canvas clears stored hot_canvas",
    "canvas_focus on a retired canvas leaves stored hot_canvas empty",
    "rebuild from the event log after retiring then focusing keeps hot_canvas empty",
    "read_board repairs a legacy snapshot naming a retired hot_canvas",
    "canvas_focus on a retired canvas clears a previously hot active canvas",
    "preserved invariant: focusing an active canvas sets stored hot_canvas and read_canvas focused",
    "preserved invariant: canvas_create with focus on a new active canvas sets hot_canvas",
    "preserved invariant: compact_context and doctor report no hot_canvas after the focused canvas is retired",
)

_BROKEN = False


def _stored_hot_canvas(root: pathlib.Path):
    path = root / ".metodoloji" / "blackboard.json"
    return json.loads(path.read_text(encoding="utf-8")).get("hot_canvas")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-hot-canvas-"))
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


def _focused_canvas(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.canvas_focus(str(root), "m")


def _retired_canvas(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.retire(str(root), "m", reason="done")


def _focus_retired(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.canvas_focus(str(root), "m")
    bb.retire(str(root), "m", reason="done")
    bb.canvas_focus(str(root), "m")


def _legacy_retired_snapshot(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.retire(str(root), "m", reason="done")
    path = root / ".metodoloji" / "blackboard.json"
    snap = json.loads(path.read_text(encoding="utf-8"))
    snap["hot_canvas"] = "m"
    path.write_text(json.dumps(snap), encoding="utf-8")


def _retire_then_focus(root):
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.retire(str(root), "m", reason="done")
    bb.canvas_focus(str(root), "m")


def _active_focus(root):
    bb.canvas_create(str(root), "a", grid="8x8")
    bb.canvas_focus(str(root), "a")
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.retire(str(root), "m", reason="done")



def _create_focused(root):
    bb.canvas_create(str(root), "fresh", grid="4x4", focus=True)


def _retire(root):
    return bb.retire(str(root), "m", reason="done")


def _focus(root, name="m"):
    return bb.canvas_focus(str(root), name)


def _rebuild(root):
    return bb.rebuild(str(root))


def _read(root):
    return bb.read_board(str(root))


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _focused_canvas, _retire,
               lambda r, _res: (_stored_hot_canvas(r) is None,
                                f"stored={_stored_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[1], _retired_canvas, _focus,
               lambda r, _res: (_stored_hot_canvas(r) is None,
                                f"stored={_stored_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[2], _retire_then_focus, _rebuild,
               lambda r, _res: (_stored_hot_canvas(r) is None,
                                f"rebuilt={_stored_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[3], _legacy_retired_snapshot, _read,
               lambda r, res: (res.get("hot_canvas") is None,
                               f"read={res.get('hot_canvas')!r}")),
        _probe(PROBE_NAMES[4], _active_focus, lambda r: _focus(r, "m"),
               lambda r, _res: (_stored_hot_canvas(r) is None,
                                f"stored={_stored_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[5], _active_focus, lambda r: _focus(r, "a"),
               lambda r, _res: (_stored_hot_canvas(r) == "a"
                                and bb.read_canvas(str(r), "a").get("focused") is True,
                                f"stored={_stored_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[6], _create_focused, _read,
               lambda r, res: (res.get("hot_canvas") == "fresh"
                               and _stored_hot_canvas(r) == "fresh",
                               f"stored={_stored_hot_canvas(r)!r}")),
        _probe(PROBE_NAMES[7], _focused_canvas, _retire,
               lambda r, _res: (
                   bb.compact_context(str(r)).get("hot_canvas") is None
                   and bb.doctor(str(r))["checks"]["focus"]["hot_canvas"] is None,
                   "compact/doctor cleared")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: retired canvas stays/becomes hot_canvas")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = fold._hot_canvas_allowed
    if _BROKEN:
        fold._hot_canvas_allowed = lambda board, name: True
    try:
        results = _probes()
    finally:
        fold._hot_canvas_allowed = original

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
    print(f"retired_hot_canvas_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
