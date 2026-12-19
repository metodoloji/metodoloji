#!/usr/bin/env python3
"""bench_duplicate_link_noop — does a duplicate link route a false alert?

    python3 scripts/bench/bench_duplicate_link_noop.py --samples docs/experiments/E-376/raw/samples.jsonl
    python3 scripts/bench/bench_duplicate_link_noop.py --broken   # rule-7 control

Probes:
  1. repeating an identical link after the first alert was consumed routes no link alert
  2. repeating an identical link when the subscriber joined after the first link routes no link alert
  3. repeating an identical link after rebuild routes no link alert
  4. repeating an identical link keeps one edge and doctor reports the board in sync
  5. preserved invariant: the first link routes one link alert to the subscriber
  6. preserved invariant: a distinct relation between the same pair routes its own alert and adds a second edge
  7. preserved invariant: a link to a new node routes an alert and adds the edge
  8. preserved invariant: a link to a retired endpoint is refused and routes no alert

`--broken` disables the duplicate-edge guard in link() (the pre-fix path), so
a repeated identical link routes a fresh alert even though the fold adds no
edge.

The metric is `duplicate_link_noop_accuracy`.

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

THRESHOLD = "duplicate_link_noop_accuracy == 1.0"

PROBE_NAMES = (
    "repeating an identical link after the first alert was consumed routes no link alert",
    "repeating an identical link when the subscriber joined after the first link routes no link alert",
    "repeating an identical link after rebuild routes no link alert",
    "repeating an identical link keeps one edge and doctor reports the board in sync",
    "preserved invariant: the first link routes one link alert to the subscriber",
    "preserved invariant: a distinct relation between the same pair routes its own alert and adds a second edge",
    "preserved invariant: a link to a new node routes an alert and adds the edge",
    "preserved invariant: a link to a retired endpoint is refused and routes no alert",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="duplicate-link-noop-"))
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


def _base(root):
    bb.write_key(str(root), "a", "v")
    bb.write_key(str(root), "b", "v")
    bb.write_key(str(root), "c", "v")


def _consumed_duplicate(root):
    _base(root)
    bb.subscribe(str(root), "w", "b", channel="notes")
    bb.link(str(root), "a", "b", "relates")
    bb.consume_alerts(str(root), "notes")


def _late_subscriber_duplicate(root):
    _base(root)
    bb.link(str(root), "a", "b", "relates")
    bb.subscribe(str(root), "w", "b", channel="notes")


def _rebuilt_duplicate(root):
    _base(root)
    bb.subscribe(str(root), "w", "b", channel="notes")
    bb.link(str(root), "a", "b", "relates")
    bb.consume_alerts(str(root), "notes")
    bb.rebuild(str(root))


def _first_link(root):
    _base(root)
    bb.subscribe(str(root), "w", "b", channel="notes")


def _consumed_first_edge(root):
    _base(root)
    bb.subscribe(str(root), "w", "b", channel="notes")
    bb.link(str(root), "a", "b", "relates")
    bb.consume_alerts(str(root), "notes")


def _star_subscriber(root):
    _base(root)
    bb.subscribe(str(root), "w", "*", channel="notes")
    bb.link(str(root), "a", "b", "relates")
    bb.consume_alerts(str(root), "notes")


def _retired_endpoint(root):
    _base(root)
    bb.subscribe(str(root), "w", "b", channel="notes")
    bb.link(str(root), "a", "b", "relates")
    bb.retire(str(root), "b", reason="old")
    bb.consume_alerts(str(root), "notes")


def _link_alerts(root):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == "notes" and a.get("kind") == "link"]


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _consumed_duplicate,
               lambda r: bb.link(str(r), "a", "b", "relates"),
               lambda r, _res: (_link_alerts(r) == [],
                                f"link alerts={len(_link_alerts(r))}")),
        _probe(PROBE_NAMES[1], _late_subscriber_duplicate,
               lambda r: bb.link(str(r), "a", "b", "relates"),
               lambda r, _res: (_link_alerts(r) == [],
                                f"link alerts={len(_link_alerts(r))}")),
        _probe(PROBE_NAMES[2], _rebuilt_duplicate,
               lambda r: bb.link(str(r), "a", "b", "relates"),
               lambda r, _res: (_link_alerts(r) == [],
                                f"link alerts={len(_link_alerts(r))}")),
        _probe(PROBE_NAMES[3], _consumed_duplicate,
               lambda r: bb.link(str(r), "a", "b", "relates"),
               lambda r, _res: (len(bb.read_board(str(r))["links"]) == 1
                                and bb.doctor(str(r))["checks"]["drift"]["in_sync"] is True,
                                f"edges={len(bb.read_board(str(r))['links'])} "
                                f"in_sync={bb.doctor(str(r))['checks']['drift']['in_sync']}")),
        _probe(PROBE_NAMES[4], _first_link,
               lambda r: bb.link(str(r), "a", "b", "relates"),
               lambda r, _res: (len(_link_alerts(r)) == 1,
                                f"link alerts={len(_link_alerts(r))}")),
        _probe(PROBE_NAMES[5], _consumed_first_edge,
               lambda r: bb.link(str(r), "a", "b", "informs"),
               lambda r, _res: (len(_link_alerts(r)) == 1
                                and len(bb.read_board(str(r))["links"]) == 2,
                                f"link alerts={len(_link_alerts(r))} "
                                f"edges={len(bb.read_board(str(r))['links'])}")),
        _probe(PROBE_NAMES[6], _star_subscriber,
               lambda r: bb.link(str(r), "a", "c", "relates"),
               lambda r, _res: (any(l["b"] == "c" for l in bb.read_board(str(r))["links"])
                                and any("'c' linked" in a.get("text", "")
                                        for a in _link_alerts(r)),
                                f"link alerts={len(_link_alerts(r))}")),
        _probe(PROBE_NAMES[7], _retired_endpoint,
               lambda r: bb.link(str(r), "a", "b", "relates"),
               lambda r, res: (res.get("ok") is False
                               and "retired" in str(res.get("error", ""))
                               and _link_alerts(r) == [],
                               f"ok={res.get('ok')!r} error={res.get('error')!r} "
                               f"alerts={len(_link_alerts(r))}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: duplicate link routes an alert")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = bb._link_edge_exists
    if _BROKEN:
        bb._link_edge_exists = lambda board, a, b, relation: False
    try:
        results = _probes()
    finally:
        bb._link_edge_exists = original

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
    print(f"duplicate_link_noop_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
