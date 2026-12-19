#!/usr/bin/env python3
"""bench_evicted_canvas_freshness — does canvas cap eviction leave a ghost retired marker?

    python3 scripts/bench/bench_evicted_canvas_freshness.py --samples docs/experiments/E-367/raw/samples.jsonl
    python3 scripts/bench/bench_evicted_canvas_freshness.py --broken   # rule-7 control

Probes:
  1. an evicted retired canvas's marker is removed from the board retired plane
  2. retired_map omits the evicted canvas
  3. rebuild from the event log after eviction derives the same cleanup
  4. preserved invariant: newest canvases remain on the board at the cap
  5. preserved invariant: a kept retired canvas's marker remains
  6. preserved invariant: a retired key's marker remains when a canvas is evicted
  7. preserved invariant: the focused canvas is still protected from eviction
  8. preserved invariant: a fresh canvas created at the evicted name after eviction is live and unretired

`--broken` removes the canvas-eviction freshness cleanup (the pre-fix fold), so
the evicted canvas's retired marker stays as a ghost.

The metric is `evicted_canvas_freshness_accuracy`.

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

THRESHOLD = "evicted_canvas_freshness_accuracy == 1.0"

PROBE_NAMES = (
    "an evicted retired canvas's marker is removed from the board retired plane",
    "retired_map omits the evicted canvas",
    "rebuild from the event log after eviction derives the same cleanup",
    "preserved invariant: newest canvases remain on the board at the cap",
    "preserved invariant: a kept retired canvas's marker remains",
    "preserved invariant: a retired key's marker remains when a canvas is evicted",
    "preserved invariant: the focused canvas is still protected from eviction",
    "preserved invariant: a fresh canvas created at the evicted name after eviction is live and unretired",
)

_BROKEN = False

# Small enough to flood quickly while keeping the real cap logic.
_CAP = 4


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="evicted-canvas-freshness-"))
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


def _fill_with_retired_first(root):
    bb.canvas_create(str(root), "old", grid="2x2")
    bb.retire(str(root), "old", reason="old")
    for i in range(_CAP):
        bb.canvas_create(str(root), f"c{i}", grid="2x2")


def _fill_kept_retired(root):
    bb.canvas_create(str(root), "old", grid="2x2")
    bb.canvas_create(str(root), "keep", grid="2x2")
    bb.retire(str(root), "keep", reason="keep")
    for i in range(_CAP - 1):
        bb.canvas_create(str(root), f"c{i}", grid="2x2")


def _fill_retired_key(root):
    bb.write_key(str(root), "prd.acme", "v")
    bb.retire(str(root), "prd.acme", reason="key done")
    _fill_with_retired_first(root)


def _fill_focused_first(root):
    bb.canvas_create(str(root), "hot", grid="2x2", focus=True)
    for i in range(_CAP):
        bb.canvas_create(str(root), f"c{i}", grid="2x2")


def _rebuild(root):
    return bb.rebuild(str(root))


def _retired_plane(root):
    return bb.read_board(str(root))["retired"]


def _canvases(root):
    return list(bb.read_board(str(root))["canvases"])


def _recreate_old(root):
    return bb.canvas_create(str(root), "old", grid="2x2")


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _fill_with_retired_first, lambda r: None,
               lambda r, _res: ("old" not in _retired_plane(r),
                                f"retired_keys={list(_retired_plane(r))}")),
        _probe(PROBE_NAMES[1], _fill_with_retired_first, lambda r: None,
               lambda r, _res: ("old" not in bb.retired_map(str(r)),
                                f"retired_map={list(bb.retired_map(str(r)))}")),
        _probe(PROBE_NAMES[2], _fill_with_retired_first, _rebuild,
               lambda r, _res: ("old" not in _retired_plane(r),
                                f"rebuilt retired={list(_retired_plane(r))}")),
        _probe(PROBE_NAMES[3], _fill_with_retired_first, lambda r: None,
               lambda r, _res: (_canvases(r) == ["c0", "c1", "c2", "c3"],
                                f"canvases={_canvases(r)}")),
        _probe(PROBE_NAMES[4], _fill_kept_retired, lambda r: None,
               lambda r, _res: ("keep" in _retired_plane(r),
                                f"retired_keys={list(_retired_plane(r))}")),
        _probe(PROBE_NAMES[5], _fill_retired_key, lambda r: None,
               lambda r, _res: ("prd.acme" in _retired_plane(r),
                                f"retired_keys={list(_retired_plane(r))}")),
        _probe(PROBE_NAMES[6], _fill_focused_first, lambda r: None,
               lambda r, _res: ("hot" in _canvases(r),
                                f"canvases={_canvases(r)}")),
        _probe(PROBE_NAMES[7], _fill_with_retired_first, _recreate_old,
               lambda r, _res: ("old" in _canvases(r)
                                and "old" not in _retired_plane(r),
                                f"canvases={_canvases(r)}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: eviction leaves the retired marker")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_cap = bb.MAX_CANVASES
    bb.MAX_CANVASES = _CAP
    if _BROKEN:
        def _pre_fix_cap(board):
            while len(board["canvases"]) > _CAP:
                protected = {board.get("hot_canvas")}
                candidates = [n for n in board["canvases"] if n not in protected]
                if not candidates:
                    return
                oldest = min(candidates, key=lambda n: board["canvases"][n].get("updated", 0.0))
                board["canvases"].pop(oldest)
        original_cap_fn = fold._cap_canvases
        original_bb_cap_fn = bb._cap_canvases
        fold._cap_canvases = _pre_fix_cap
        bb._cap_canvases = _pre_fix_cap
    else:
        original_cap_fn = original_bb_cap_fn = None
    try:
        results = _probes()
    finally:
        bb.MAX_CANVASES = original_cap
        if _BROKEN and original_cap_fn is not None:
            fold._cap_canvases = original_cap_fn
            bb._cap_canvases = original_bb_cap_fn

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
    print(f"evicted_canvas_freshness_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
