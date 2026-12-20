#!/usr/bin/env python3
"""bench_cap_eviction_link_cleanup — does cap eviction drop incident links?

    python3 scripts/bench/bench_cap_eviction_link_cleanup.py --samples docs/experiments/E-379/raw/samples.jsonl
    python3 scripts/bench/bench_cap_eviction_link_cleanup.py --broken   # rule-7 control

Probes:
  1. key cap eviction removes links incident to the evicted key
  2. neighbors of a surviving key no longer list the evicted key
  3. doctor graph reports no orphan edge endpoint for the evicted key
  4. canvas cap eviction removes links touching the evicted canvas:<name> node
  5. neighbors of a surviving key no longer list the evicted canvas
  6. doctor graph reports no orphan edge endpoint for the evicted canvas
  7. rebuild from the event log after cap evictions keeps the ghost links removed and doctor in sync
  8. preserved invariant: links between surviving keys and canvases survive eviction, the focused canvas is protected with its links, and evicted freshness metadata stays dropped

`--broken` wraps the cap folds to restore links incident to the evicted key or
canvas (the pre-fix path), so ghost edges remain.

The metric is `cap_eviction_link_cleanup_accuracy`.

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

THRESHOLD = "cap_eviction_link_cleanup_accuracy == 1.0"

PROBE_NAMES = (
    "key cap eviction removes links incident to the evicted key",
    "neighbors of a surviving key no longer list the evicted key",
    "doctor graph reports no orphan edge endpoint for the evicted key",
    "canvas cap eviction removes links touching the evicted canvas:<name> node",
    "neighbors of a surviving key no longer list the evicted canvas",
    "doctor graph reports no orphan edge endpoint for the evicted canvas",
    "rebuild from the event log after cap evictions keeps the ghost links removed and doctor in sync",
    "preserved invariant: links between surviving keys and canvases survive eviction, the focused canvas is protected with its links, and evicted freshness metadata stays dropped",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="cap-eviction-link-cleanup-"))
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


def _key_cap_setup(root):
    bb.write_key(str(root), "old", "v")
    bb.write_key(str(root), "keep", "v", hot=True)
    bb.write_key(str(root), "status", "in-progress")
    bb.link(str(root), "old", "keep", "relates")
    bb.link(str(root), "status", "old", "relates")
    bb.link(str(root), "keep", "status", "informs")
    bb.retire(str(root), "old", reason="done")


def _overflow_keys(root):
    for i in range(bb.MAX_KEYS + 1):
        bb.write_key(str(root), f"x{i:04d}", "v")
    return None


def _canvas_cap_setup(root):
    bb.write_key(str(root), "k", "v", hot=True)
    bb.canvas_create(str(root), "old", grid="8x8")
    bb.canvas_create(str(root), "keep", grid="8x8", focus=True)
    bb.link(str(root), "canvas:old", "k", "relates")
    bb.link(str(root), "k", "canvas:old", "informs")
    bb.link(str(root), "k", "canvas:keep", "relates")
    bb.retire(str(root), "old", reason="done")


def _overflow_canvases(root):
    for i in range(bb.MAX_CANVASES):
        bb.canvas_create(str(root), f"x{i:04d}", grid="8x8")
    return None


def _links(root):
    return bb.read_board(str(root))["links"]


def _nodes_of(root, node):
    return [n["node"] for n in bb.neighbors(str(root), node)]


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _key_cap_setup, _overflow_keys,
               lambda r, _res: ("old" not in bb.read_board(str(r))["keys"]
                                and not any("old" in (l["a"], l["b"])
                                            for l in _links(r)),
                                f"links={_links(r)!r}")),
        _probe(PROBE_NAMES[1], _key_cap_setup, _overflow_keys,
               lambda r, _res: ("old" not in _nodes_of(r, "keep")
                                and "status" in _nodes_of(r, "keep"),
                                f"neighbors={_nodes_of(r, 'keep')!r}")),
        _probe(PROBE_NAMES[2], _key_cap_setup, _overflow_keys,
               lambda r, _res: (bb.doctor(str(r))["checks"]["graph"]["orphans"] == [],
                                f"orphans={bb.doctor(str(r))['checks']['graph']['orphans']!r}")),
        _probe(PROBE_NAMES[3], _canvas_cap_setup, _overflow_canvases,
               lambda r, _res: ("old" not in bb.read_board(str(r))["canvases"]
                                and not any("canvas:old" in (l["a"], l["b"])
                                            for l in _links(r)),
                                f"links={_links(r)!r}")),
        _probe(PROBE_NAMES[4], _canvas_cap_setup, _overflow_canvases,
               lambda r, _res: ("canvas:old" not in _nodes_of(r, "k")
                                and "canvas:keep" in _nodes_of(r, "k"),
                                f"neighbors={_nodes_of(r, 'k')!r}")),
        _probe(PROBE_NAMES[5], _canvas_cap_setup, _overflow_canvases,
               lambda r, _res: (bb.doctor(str(r))["checks"]["graph"]["orphans"] == [],
                                f"orphans={bb.doctor(str(r))['checks']['graph']['orphans']!r}")),
        _probe(PROBE_NAMES[6], _canvas_cap_setup,
               lambda r: (_overflow_canvases(r), bb.rebuild(str(r))),
               lambda r, _res: ("old" not in bb.read_board(str(r))["canvases"]
                                and not any("canvas:old" in (l["a"], l["b"])
                                            for l in _links(r))
                                and bb.doctor(str(r))["checks"]["graph"]["orphans"] == []
                                and bb.doctor(str(r))["checks"]["drift"]["in_sync"] is True,
                                f"links={_links(r)!r} "
                                f"orphans={bb.doctor(str(r))['checks']['graph']['orphans']!r}")),
        _probe(PROBE_NAMES[7], _canvas_cap_setup, _overflow_canvases,
               lambda r, _res: ("keep" in bb.read_board(str(r))["canvases"]
                                and bb.read_board(str(r))["hot_canvas"] == "keep"
                                and any(l.get("a") == "k" and l.get("b") == "canvas:keep"
                                        for l in _links(r))
                                and bb.retired_map(str(r)) == {},
                                f"links={_links(r)!r} "
                                f"hot_canvas={bb.read_board(str(r))['hot_canvas']!r} "
                                f"retired={bb.retired_map(str(r))!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: cap eviction leaves incident links")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_keys = bb._cap_keys
    original_canvases = bb._cap_canvases
    if _BROKEN:
        def _broken_cap_keys(board):
            before_keys = set(board.get("keys", {}))
            before_links = list(board.get("links", []))
            original_keys(board)
            evicted = before_keys - set(board.get("keys", {}))
            restored = [
                l for l in before_links
                if l.get("a") in evicted or l.get("b") in evicted]
            for l in restored:
                if l not in board.get("links", []):
                    board["links"].append(l)

        def _broken_cap_canvases(board):
            before_canvases = set(board.get("canvases", {}))
            before_links = list(board.get("links", []))
            original_canvases(board)
            evicted = before_canvases - set(board.get("canvases", {}))
            evicted_nodes = {f"canvas:{n}" for n in evicted}
            restored = [
                l for l in before_links
                if l.get("a") in evicted_nodes or l.get("b") in evicted_nodes]
            for l in restored:
                if l not in board.get("links", []):
                    board["links"].append(l)

        bb._cap_keys = _broken_cap_keys
        bb._cap_canvases = _broken_cap_canvases
    try:
        results = _probes()
    finally:
        bb._cap_keys = original_keys
        bb._cap_canvases = original_canvases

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
    print(f"cap_eviction_link_cleanup_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
