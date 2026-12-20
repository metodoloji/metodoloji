#!/usr/bin/env python3
"""bench_forget_link_cleanup — does forgetting a key drop its graph links?

    python3 scripts/bench/bench_forget_link_cleanup.py --samples docs/experiments/E-377/raw/samples.jsonl
    python3 scripts/bench/bench_forget_link_cleanup.py --broken   # rule-7 control

Probes:
  1. forgetting a linked key removes its link from the board
  2. neighbors of the former neighbor no longer list the forgotten key
  3. doctor graph reports no orphan edge endpoint for the forgotten key
  4. a link touching a forgotten key to a canvas is removed
  5. rebuild from the event log after forget keeps the forgotten key's links removed
  6. preserved invariant: links between other keys survive forget untouched and neighbors still see them
  7. preserved invariant: forgetting a key still removes the key, its retired marker and witness anchor while keeping bridge and hot protections
  8. preserved invariant: link routing and retired-endpoint refusal on remaining keys keep their behavior

`--broken` restores the pre-fix key-forget fold (key, marker and witness
removed, links left behind), so ghost edges remain.

The metric is `forget_link_cleanup_accuracy`.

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

THRESHOLD = "forget_link_cleanup_accuracy == 1.0"

PROBE_NAMES = (
    "forgetting a linked key removes its link from the board",
    "neighbors of the former neighbor no longer list the forgotten key",
    "doctor graph reports no orphan edge endpoint for the forgotten key",
    "a link touching a forgotten key to a canvas is removed",
    "rebuild from the event log after forget keeps the forgotten key's links removed",
    "preserved invariant: links between other keys survive forget untouched and neighbors still see them",
    "preserved invariant: forgetting a key still removes the key, its retired marker and witness anchor while keeping bridge and hot protections",
    "preserved invariant: link routing and retired-endpoint refusal on remaining keys keep their behavior",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="forget-link-cleanup-"))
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


def _linked_keys(root):
    bb.write_key(str(root), "old", "v")
    bb.write_key(str(root), "a", "v")
    bb.write_key(str(root), "b", "v")
    bb.link(str(root), "old", "a", "relates")
    bb.link(str(root), "a", "old", "informs")
    bb.link(str(root), "a", "b", "relates")


def _linked_canvas(root):
    bb.write_key(str(root), "old", "v")
    bb.canvas_create(str(root), "m")
    bb.write_key(str(root), "a", "v")
    bb.link(str(root), "old", "canvas:m", "relates")
    bb.link(str(root), "old", "a", "relates")
    bb.link(str(root), "a", "canvas:m", "informs")


def _link_routing_remaining(root):
    _linked_keys(root)
    bb.write_key(str(root), "old", "v")
    bb.write_key(str(root), "retired", "v")
    bb.retire(str(root), "retired", reason="done")
    bb.subscribe(str(root), "w", "b", channel="notes")


def _with_meta_and_protections(root):
    bb.write_key(str(root), "old", "v")
    bb.write_key(str(root), "keep", "v")
    bb.write_key(str(root), "hot", "v", hot=True)
    bb.retire(str(root), "old", reason="done")
    bb.write_key(str(root), "status", "in-progress")


def _links(root):
    return bb.read_board(str(root))["links"]


def _has_edge(root, a, b):
    return any(l.get("a") == a and l.get("b") == b for l in _links(root))


def _forget_then_links(root):
    bb.forget_key(str(root), "old")
    bb.link(str(root), "a", "new-node", "relates")
    return bb.link(str(root), "a", "retired", "relates")


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _linked_keys,
               lambda r: bb.forget_key(str(r), "old"),
               lambda r, _res: (not any("old" in (l.get("a"), l.get("b"))
                                        for l in _links(r)),
                                f"links={len(_links(r))}")),
        _probe(PROBE_NAMES[1], _linked_keys,
               lambda r: (bb.forget_key(str(r), "old"),
                          [n["node"] for n in bb.neighbors(str(r), "a")])[1],
               lambda r, res: ("old" not in res and "b" in res,
                               f"neighbors={res!r}")),
        _probe(PROBE_NAMES[2], _linked_keys,
               lambda r: (bb.forget_key(str(r), "old"),
                          bb.doctor(str(r))["checks"]["graph"])[1],
               lambda r, graph: (graph.get("orphans") == [],
                                 f"orphans={graph.get('orphans')!r}")),
        _probe(PROBE_NAMES[3], _linked_canvas,
               lambda r: bb.forget_key(str(r), "old"),
               lambda r, _res: (not any("old" in (l.get("a"), l.get("b"))
                                        for l in _links(r))
                                and _has_edge(r, "a", "canvas:m"),
                                f"links={_links(r)!r}")),
        _probe(PROBE_NAMES[4], _linked_keys,
               lambda r: (bb.forget_key(str(r), "old"), bb.rebuild(str(r))),
               lambda r, _res: (not any("old" in (l.get("a"), l.get("b"))
                                        for l in _links(r))
                                and _has_edge(r, "a", "b"),
                                f"rebuilt links={_links(r)!r}")),
        _probe(PROBE_NAMES[5], _linked_keys,
               lambda r: (bb.forget_key(str(r), "old"),
                          [n["node"] for n in bb.neighbors(str(r), "a")])[1],
               lambda r, res: (_has_edge(r, "a", "b")
                               and set(res) == {"b"},
                               f"links={_links(r)!r} neighbors={res!r}")),
        _probe(PROBE_NAMES[6], _with_meta_and_protections,
               lambda r: (bb.forget_key(str(r), "old"),
                          bb.forget_key(str(r), "status"),
                          bb.forget_key(str(r), "hot"))[1:],
               lambda r, res: (len(res) == 2
                               and all(x.get("ok") is False for x in res)
                               and "old" not in bb.read_board(str(r))["keys"]
                               and "old" not in bb.retired_map(str(r))
                               and "old" not in bb.witness_map(str(r))
                               and "status" in bb.read_board(str(r))["keys"]
                               and "hot" in bb.read_board(str(r))["keys"],
                               f"protections={[x.get('ok') for x in res]!r}")),
        _probe(PROBE_NAMES[7], _link_routing_remaining,
               lambda r: _forget_then_links(r),
               lambda r, res: (res.get("ok") is False
                               and "retired" in str(res.get("error", ""))
                               and any(a.get("kind") == "link"
                                       for a in bb.read_board(str(r))["alerts"]),
                               f"retired_ok={res.get('ok')!r} "
                               f"alerts={len(bb.read_board(str(r))['alerts'])}")),
    ]


def _pre_fix_apply(board, ev, original):
    if ev.get("event") == "key-forget":
        fkey = str(ev.get("key", ""))[:200]
        board["keys"].pop(fkey, None)
        board["retired"].pop(fkey, None)
        board["witness"].pop(fkey, None)
        return
    original(board, ev)


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: forget leaves incident links behind")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_apply = bb._apply_event
    if _BROKEN:
        def _broken_apply(board, ev):
            _pre_fix_apply(board, ev, original_apply)
        bb._apply_event = _broken_apply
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
    print(f"forget_link_cleanup_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
