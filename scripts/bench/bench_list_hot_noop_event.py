#!/usr/bin/env python3
"""bench_list_hot_noop_event — do no-op list edits and focus calls append events?

    python3 scripts/bench/bench_list_hot_noop_event.py --samples docs/experiments/E-383/raw/samples.jsonl
    python3 scripts/bench/bench_list_hot_noop_event.py --broken   # rule-7 control

Probes:
  1. list_remove of an absent item and an out-of-range index appends no event and returns removed zero with unchanged count
  2. list_clear on an empty list, a missing list and an already-cleared list appends no event and returns cleared zero
  3. list_remove on a retired list with an absent item appends no event and keeps the retirement marker
  4. set_hot focusing the already-hot key appends no event and returns the same hot key
  5. set_hot clearing focus when focus is already absent appends no event and returns hot null
  6. set_hot focusing a missing or retired key when no focus is set appends no event and returns hot null
  7. rebuild from the event log after the no-op list and focus calls preserves the board, updated timestamps, hot key and retired markers while doctor drift stays in sync
  8. preserved invariant: real list_add, list_remove, list_clear and set_hot to another key each append one event, change state, real focus on a second key switches hot, and a real list_add on a watched list still routes one update alert

`--broken` disables the no-op event guards so every no-op list and focus call
appends an event, as the pre-fix path did.

The metric is `list_hot_noop_event_accuracy`.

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

THRESHOLD = "list_hot_noop_event_accuracy == 1.0"

PROBE_NAMES = (
    "list_remove of an absent item and an out-of-range index appends no event and returns removed zero with unchanged count",
    "list_clear on an empty list, a missing list and an already-cleared list appends no event and returns cleared zero",
    "list_remove on a retired list with an absent item appends no event and keeps the retirement marker",
    "set_hot focusing the already-hot key appends no event and returns the same hot key",
    "set_hot clearing focus when focus is already absent appends no event and returns hot null",
    "set_hot focusing a missing or retired key when no focus is set appends no event and returns hot null",
    "rebuild from the event log after the no-op list and focus calls preserves the board, updated timestamps, hot key and retired markers while doctor drift stays in sync",
    "preserved invariant: real list_add, list_remove, list_clear and set_hot to another key each append one event, change state, real focus on a second key switches hot, and a real list_add on a watched list still routes one update alert",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="list-hot-noop-event-"))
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


def _with_item(root):
    bb.list_add(str(root), "l", "i1")


def _with_empty_list(root):
    bb.write_key(str(root), "l", "", type_="list")


def _with_retired_list(root):
    bb.list_add(str(root), "l", "i1")
    bb.retire(str(root), "l", reason="done")


def _with_hot_key(root):
    bb.write_key(str(root), "a", "v")
    bb.write_key(str(root), "b", "v")
    bb.set_hot(str(root), "a")


def _with_retired_key(root):
    bb.write_key(str(root), "old", "v")
    bb.retire(str(root), "old", reason="done")


def _with_watched_list(root):
    bb.list_add(str(root), "l", "i1")
    bb.subscribe(str(root), "w", "l", channel="notes")


def _delta(root, fn):
    before = _events(root)
    ack = fn()
    return {"delta": _events(root) - before, "ack": ack}


def _two_noops(root, fn_a, fn_b):
    a = _delta(root, lambda: fn_a(root))
    b = _delta(root, lambda: fn_b(root))
    return {"a": a, "b": b}


def _three_noops(root, *fns):
    return [_delta(root, lambda f=f: f(root)) for f in fns]


def _noop_then_rebuild(root):
    before = bb.read_board(str(root))
    before_events = _events(root)
    bb.list_remove(str(root), "l", item="zz")
    bb.list_remove(str(root), "l", index=99)
    bb.set_hot(str(root), "l")
    bb.list_clear(str(root), "e")
    bb.list_clear(str(root), "e")
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"before_events": before_events, "after_events": _events(str(root)),
            "before_updated": before["keys"]["l"]["updated"],
            "after_updated": after["keys"]["l"]["updated"],
            "before_hot": before.get("hot"), "after_hot": after.get("hot"),
            "value": after["keys"]["l"]["value"],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"],
            "retired": "l" in bb.retired_map(str(root))}


def _real_operations(root):
    steps = []

    def step(fn, check):
        before = _events(root)
        ack = fn()
        delta = _events(root) - before
        steps.append(delta == 1 and bool(check(ack)))

    step(lambda: bb.list_add(str(root), "l", "i2"),
         lambda ack: ack["count"] == 2)
    step(lambda: bb.list_remove(str(root), "l", index=0),
         lambda ack: ack["removed"] == 1 and ack["count"] == 1)
    step(lambda: bb.list_clear(str(root), "l"),
         lambda ack: ack["cleared"] == 1)
    step(lambda: bb.set_hot(str(root), "a"),
         lambda ack: ack["hot"] == "a")
    step(lambda: bb.set_hot(str(root), "b"),
         lambda ack: ack["hot"] == "b")
    return {"steps": steps}


def _real_add_watched(root):
    before = [a for a in bb.pending_alerts(str(root), "notes")
              if a.get("kind") == "update"]
    bb.list_add(str(root), "l", "i2")
    after = [a for a in bb.pending_alerts(str(root), "notes")
             if a.get("kind") == "update"]
    return {"before": len(before), "after": len(after)}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _with_item,
               lambda r: _two_noops(r, lambda x: bb.list_remove(str(x), "l", item="zz"),
                                    lambda x: bb.list_remove(str(x), "l", index=99)),
               lambda r, res: (res["a"]["delta"] == 0 and res["b"]["delta"] == 0
                               and res["a"]["ack"]["removed"] == 0
                               and res["b"]["ack"]["removed"] == 0
                               and res["a"]["ack"]["count"] == 1
                               and res["b"]["ack"]["count"] == 1,
                               f"a={res['a']['delta']} b={res['b']['delta']}")),
        _probe(PROBE_NAMES[1], _with_empty_list,
               lambda r: _three_noops(r,
                                      lambda x: bb.list_clear(str(x), "l"),
                                      lambda x: bb.list_clear(str(x), "ghost"),
                                      lambda x: bb.list_clear(str(x), "l")),
               lambda r, res: (all(x["delta"] == 0 for x in res)
                               and all(x["ack"]["cleared"] == 0 for x in res),
                               f"deltas={[x['delta'] for x in res]!r}")),
        _probe(PROBE_NAMES[2], _with_retired_list,
               lambda r: _delta(r, lambda: bb.list_remove(str(r), "l", item="zz")),
               lambda r, res: (res["delta"] == 0
                               and res["ack"]["removed"] == 0
                               and "l" in bb.retired_map(str(r)),
                               f"delta={res['delta']} retired={'l' in bb.retired_map(str(r))}")),
        _probe(PROBE_NAMES[3], _with_hot_key,
               lambda r: _delta(r, lambda: bb.set_hot(str(r), "a")),
               lambda r, res: (res["delta"] == 0 and res["ack"]["hot"] == "a",
                               f"delta={res['delta']} hot={res['ack'].get('hot')!r}")),
        _probe(PROBE_NAMES[4], _with_hot_key,
               lambda r: (bb.set_hot(str(r), None),
                          _delta(r, lambda: bb.set_hot(str(r), None))),
               lambda r, res: (res[0]["hot"] is None
                               and res[1]["delta"] == 0
                               and res[1]["ack"]["hot"] is None,
                               f"delta={res[1]['delta']} hot={res[1]['ack'].get('hot')!r}")),
        _probe(PROBE_NAMES[5], _with_retired_key,
               lambda r: _two_noops(r, lambda x: bb.set_hot(str(x), "ghost"),
                                    lambda x: bb.set_hot(str(x), "old")),
               lambda r, res: (res["a"]["delta"] == 0 and res["b"]["delta"] == 0
                               and res["a"]["ack"]["hot"] is None
                               and res["b"]["ack"]["hot"] is None,
                               f"a={res['a']['delta']} b={res['b']['delta']}")),
        _probe(PROBE_NAMES[6], lambda r: (_with_item(r),
                                          bb.write_key(str(r), "e", "", type_="list"),
                                          bb.set_hot(str(r), "l")),
               lambda r: _noop_then_rebuild(r),
               lambda r, res: (res["before_events"] == res["after_events"]
                               and res["before_updated"] == res["after_updated"]
                               and res["before_hot"] == "l" and res["after_hot"] == "l"
                               and res["value"] == ["i1"]
                               and res["drift"] is True
                               and res["retired"] is False,
                               f"events {res['before_events']}->{res['after_events']} "
                               f"drift={res['drift']!r}")),
        _probe(PROBE_NAMES[7], lambda r: (bb.list_add(str(r), "l", "i1"),
                                          bb.write_key(str(r), "a", "v"),
                                          bb.write_key(str(r), "b", "v")),
               lambda r: (_real_operations(r),
                          bb.subscribe(str(r), "w", "l", channel="notes"),
                          _real_add_watched(r)),
               lambda r, res: (all(res[0]["steps"])
                               and res[2]["after"] == res[2]["before"] + 1,
                               f"steps={res[0]['steps']!r} alerts={res[2]}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: no-op list and focus calls append events")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_guard = bb._noop_event_guard
    if _BROKEN:
        bb._noop_event_guard = lambda: False
    try:
        results = _probes()
    finally:
        bb._noop_event_guard = original_guard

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
    print(f"list_hot_noop_event_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
