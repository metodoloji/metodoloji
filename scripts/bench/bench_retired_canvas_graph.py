#!/usr/bin/env python3
"""bench_retired_canvas_graph — does the graph plane treat a retired canvas as withdrawn?

    python3 scripts/bench/bench_retired_canvas_graph.py --samples docs/experiments/E-363/raw/samples.jsonl
    python3 scripts/bench/bench_retired_canvas_graph.py --broken   # rule-7 control

Probes:
  1. link from an active key to a retired canvas is refused
  2. link from a retired canvas to an active key is refused
  3. a refused link adds no edge
  4. neighbors of an active key omits a retired canvas previously linked by owns
  5. neighbors of a retired canvas is empty
  6. doctor reports the leftover edge to a retired canvas as a graph orphan
  7. preserved invariant: linking an active key to an active canvas succeeds and neighbors includes it
  8. preserved invariant: doctor reports no orphan for an edge to an active canvas

`--broken` disables retired-canvas node normalization (the pre-fix path), so a
retired canvas still accepts links, reads as a live neighbor and is never an
orphan.

The metric is `retired_canvas_graph_accuracy`.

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

THRESHOLD = "retired_canvas_graph_accuracy == 1.0"

PROBE_NAMES = (
    "link from an active key to a retired canvas is refused",
    "link from a retired canvas to an active key is refused",
    "a refused link adds no edge",
    "neighbors of an active key omits a retired canvas previously linked by owns",
    "neighbors of a retired canvas is empty",
    "doctor reports the leftover edge to a retired canvas as a graph orphan",
    "preserved invariant: linking an active key to an active canvas succeeds and neighbors includes it",
    "preserved invariant: doctor reports no orphan for an edge to an active canvas",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-canvas-graph-"))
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


def _retired_canvas_and_key(root):
    bb.write_key(str(root), "prd.acme", "v")
    bb.canvas_create(str(root), "m", grid="8x8")
    bb.retire(str(root), "m", reason="done")


def _active_canvas_and_key(root):
    bb.write_key(str(root), "prd.acme", "v")
    bb.canvas_create(str(root), "live", grid="8x8")


def _owned_then_retired(root):
    bb.write_key(str(root), "prd.acme", "v", hot=True)
    bb.canvas_create(str(root), "m", grid="8x8", focus=True)
    bb.retire(str(root), "m", reason="done")


def _orphans(root):
    return bb.doctor(str(root))["checks"]["graph"]["orphans"]


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_canvas_and_key,
               lambda r: bb.link(str(r), "prd.acme", "canvas:m", "relates"),
               lambda r, res: (res.get("ok") is False, f"ok={res.get('ok')!r}")),
        _probe(PROBE_NAMES[1], _retired_canvas_and_key,
               lambda r: bb.link(str(r), "canvas:m", "prd.acme", "relates"),
               lambda r, res: (res.get("ok") is False, f"ok={res.get('ok')!r}")),
        _probe(PROBE_NAMES[2], _retired_canvas_and_key,
               lambda r: bb.link(str(r), "prd.acme", "canvas:m", "relates"),
               lambda r, _res: (bb.read_board(str(r))["links"] == [],
                                f"links={len(bb.read_board(str(r))['links'])}")),
        _probe(PROBE_NAMES[3], _owned_then_retired,
               lambda r: bb.neighbors(str(r), "prd.acme"),
               lambda r, res: (res == [], f"neighbors={res!r}")),
        _probe(PROBE_NAMES[4], _owned_then_retired,
               lambda r: bb.neighbors(str(r), "canvas:m"),
               lambda r, res: (res == [], f"neighbors={res!r}")),
        _probe(PROBE_NAMES[5], _owned_then_retired, lambda r: _orphans(r),
               lambda r, _res: ("canvas:m" in _orphans(r),
                                f"orphans={_orphans(r)!r}")),
        _probe(PROBE_NAMES[6], _active_canvas_and_key,
               lambda r: bb.link(str(r), "prd.acme", "canvas:live", "relates"),
               lambda r, res: (res.get("ok") is True
                               and any(n["node"] == "canvas:live"
                                       for n in bb.neighbors(str(r), "prd.acme")),
                               f"ok={res.get('ok')!r}")),
        _probe(PROBE_NAMES[7], _active_canvas_and_key,
               lambda r: bb.link(str(r), "prd.acme", "canvas:live", "relates"),
               lambda r, _res: (_orphans(r) == [], f"orphans={_orphans(r)!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: retired canvas counts as a live node")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = bb._retired_node
    if _BROKEN:
        bb._retired_node = lambda board, node: (
            node if node in (board.get("retired") or {}) else None)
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
    print(f"retired_canvas_graph_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
