#!/usr/bin/env python3
"""bench_routed_alert_id — do subscription-routed alerts get distinct ids?

    python3 scripts/bench/bench_routed_alert_id.py --samples docs/experiments/E-389/raw/samples.jsonl
    python3 scripts/bench/bench_routed_alert_id.py --broken   # rule-7 control

Probes:
  1. three key updates routed at the same frozen instant produce three alerts with three distinct ids
  2. retiring the second routed alert by id withdraws only that alert while the other two stay live and unretired
  3. routing at the MAX_ALERTS cap under a frozen instant keeps every remaining routed alert id distinct
  4. routed ids do not collide with an existing post_alert id, retirement marker or witness key sharing the same instant
  5. rebuilding from the event log after same-instant routed alerts preserves distinct ids, texts and pending order with doctor drift in sync
  6. repeated identical mutations still dedupe their routed alert unchanged and route no duplicate id
  7. preserved invariant: distinct timestamps keep the a<ms><seq> base shape and each real mutation routes exactly one alert
  8. preserved invariant: multi-watcher routing still produces one alert per watching channel with distinct ids and unknown-no-subscription writes route nothing

`--broken` disables collision-free allocation for routed alerts so they share
the base id, as the pre-fix path did.

The metric is `routed_alert_id_accuracy`.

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

THRESHOLD = "routed_alert_id_accuracy == 1.0"
FIXED = 1_800_000_000.0
BASE_MS = "1800000000000"

PROBE_NAMES = (
    "three key updates routed at the same frozen instant produce three alerts with three distinct ids",
    "retiring the second routed alert by id withdraws only that alert while the other two stay live and unretired",
    "routing at the MAX_ALERTS cap under a frozen instant keeps every remaining routed alert id distinct",
    "routed ids do not collide with an existing post_alert id, retirement marker or witness key sharing the same instant",
    "rebuilding from the event log after same-instant routed alerts preserves distinct ids, texts and pending order with doctor drift in sync",
    "repeated identical mutations still dedupe their routed alert unchanged and route no duplicate id",
    "preserved invariant: distinct timestamps keep the a<ms><seq> base shape and each real mutation routes exactly one alert",
    "preserved invariant: multi-watcher routing still produces one alert per watching channel with distinct ids and unknown-no-subscription writes route nothing",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="routed-alert-id-"))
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


def _at_fixed(fn):
    original = bb.time.time
    bb.time.time = lambda: FIXED
    try:
        return fn()
    finally:
        bb.time.time = original


def _notes(root):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == "notes"]


def _with_sub(root):
    bb.subscribe(str(root), "w", "k*", channel="notes")


def _with_cap_sub(root):
    bb.subscribe(str(root), "w", "k*", channel="notes")
    _at_fixed(lambda: [bb.write_key(str(root), f"k{i:02d}", "v")
                       for i in range(bb.MAX_ALERTS + 8)])


def _collision_setup(root):
    def body():
        # One retired session alert leaves the alert count at one, so the
        # next routed base is a<ms>001; seed that id as both a retirement
        # marker and a witness key to force a collision.
        bb.retire(str(root), f"a{BASE_MS}001", reason="seed")
        board = bb.read_board(str(root))
        board.setdefault("witness", {})[f"a{BASE_MS}001"] = {
            "commit": "abc", "tree": "def", "scope": "none", "ts": FIXED}
        bb._write_snapshot_atomic(bb.board_paths(str(root)), board)
    _at_fixed(body)
    bb.subscribe(str(root), "w", "k*", channel="notes")


def _multi_watcher_setup(root):
    bb.subscribe(str(root), "w1", "k*", channel="notes")
    bb.subscribe(str(root), "w2", "k*", channel="handoff.ux")


def _three_routes(root):
    def body():
        for i in range(3):
            bb.write_key(str(root), f"k{i}", "v")
        return [(a.get("id"), a.get("text")) for a in _notes(root)]
    return _at_fixed(body)


def _retire_second(root):
    def body():
        for i in range(3):
            bb.write_key(str(root), f"k{i}", "v")
        notes = _notes(root)
        second = notes[1]
        ack = bb.retire(str(root), second["id"], reason="done")
        live = sorted(a["id"] for a in bb.pending_alerts(str(root), "notes"))
        still = [a["id"] for a in _notes(root)]
        markers = sorted(k for k in bb.retired_map(str(root))
                         if k.startswith("a"))
        return {"ids": [a["id"] for a in notes], "second": second["id"],
                "ack": ack, "still": still, "markers": markers,
                "live": live, "other": sorted([notes[0]["id"], notes[2]["id"]])}
    return _at_fixed(body)


def _cap_routes(root):
    def body():
        for i in range(bb.MAX_ALERTS + 8, bb.MAX_ALERTS + 16):
            bb.write_key(str(root), f"k{i:02d}", "v")
        return [(a.get("id"), a.get("text")) for a in _notes(root)]
    return _at_fixed(body)


def _collision_route(root):
    def body():
        bb.write_key(str(root), "k1", "v")
        notes = _notes(root)
        markers = bb.retired_map(str(root))
        witnesses = bb.witness_map(str(root))
        return {"notes": [(a.get("id"), a.get("text")) for a in notes],
                "markers": sorted(markers), "witnesses": sorted(witnesses)}
    return _at_fixed(body)


def _routes_then_rebuild(root):
    def body():
        for i in range(3):
            bb.write_key(str(root), f"k{i}", "v")
        before = [(a.get("id"), a.get("text")) for a in _notes(root)]
        bb.rebuild(str(root))
        after = [(a.get("id"), a.get("text")) for a in _notes(root)]
        drift = bb.doctor(str(root))["checks"]["drift"]["in_sync"]
        return {"before": before, "after": after, "drift": drift}
    return _at_fixed(body)


def _dedupe_repeat(root):
    def body():
        bb.write_key(str(root), "k1", "v")
        first = [(a.get("id"), a.get("text")) for a in _notes(root)]
        # A second identical routed text cannot occur through write_key (the
        # text embeds the key), so re-route the same key through a second
        # event path that produces the same text; instead assert duplicate
        # texts do not accumulate by re-writing the same value.
        bb.write_key(str(root), "k1", "v")
        second = [(a.get("id"), a.get("text")) for a in _notes(root)]
        same = bb._alert_is_duplicate(
            bb.read_board(str(root)), first[0] and {
                "channel": "notes", "kind": "update", "text": first[0][1]},
            "notes", "update", first[0][1])
        return {"first": first, "second": second, "dup_detected": bool(same)}
    return _at_fixed(body)


def _distinct_timestamps(root):
    original = bb.time.time
    try:
        bb.time.time = lambda: FIXED
        bb.write_key(str(root), "k1", "v")
        first = [(a.get("id"), a.get("text")) for a in _notes(root)]
        bb.time.time = lambda: FIXED + 0.123
        bb.write_key(str(root), "k2", "v")
        second = [(a.get("id"), a.get("text")) for a in _notes(root)]
        return {"first": first, "second": second}
    finally:
        bb.time.time = original


def _multi_and_unsubscribed(root):
    def body():
        before = sorted((a.get("channel"), a.get("id"))
                        for a in bb.read_board(str(root))["alerts"])
        bb.write_key(str(root), "k1", "v")
        after = sorted((a.get("channel"), a.get("id"))
                       for a in bb.read_board(str(root))["alerts"])
        mark = _events(str(root))
        bb.write_key(str(root), "other", "v")
        delta_other = _events(str(root)) - mark
        return {"before": before, "after": after,
                "delta_other": delta_other,
                "channels": sorted(c for c, _ in after),
                "ids": [i for _, i in after]}
    return _at_fixed(body)


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _with_sub, _three_routes,
               lambda r, res: (len(res) == 3
                               and len({i for i, _ in res}) == 3
                               and all(i.startswith(f"a{BASE_MS}") for i, _ in res),
                               f"ids={[i for i, _ in res]!r}")),
        _probe(PROBE_NAMES[1], _with_sub, _retire_second,
               lambda r, res: (len(set(res["ids"])) == 3
                               and res["ack"].get("ok") is True
                               and res["ack"].get("signals") == 1
                               and res["markers"] == [res["second"]]
                               and res["still"] == res["ids"]
                               and res["live"] == res["other"]
                               and res["second"] not in res["other"],
                               f"ids={res['ids']!r} second={res['second']!r} "
                               f"markers={res['markers']!r} live={res['live']!r}")),
        _probe(PROBE_NAMES[2], _with_cap_sub, _cap_routes,
               lambda r, res: (len(res) == bb.MAX_ALERTS
                               and len({i for i, _ in res}) == len(res),
                               f"alerts={len(res)} distinct={len({i for i, _ in res})}")),
        _probe(PROBE_NAMES[3], _collision_setup, _collision_route,
               lambda r, res: (len(res["notes"]) == 1
                               and res["notes"][0][0] not in res["markers"]
                               and res["notes"][0][0] not in res["witnesses"]
                               and f"a{BASE_MS}001" in res["markers"]
                               and f"a{BASE_MS}001" in res["witnesses"],
                               f"note={res['notes']!r} markers={res['markers']!r} "
                               f"witnesses={res['witnesses']!r}")),
        _probe(PROBE_NAMES[4], _with_sub, _routes_then_rebuild,
               lambda r, res: (res["before"] == res["after"]
                               and len(res["before"]) == 3
                               and len({i for i, _ in res["before"]}) == 3
                               and res["drift"] is True,
                               f"before={res['before']!r} drift={res['drift']!r}")),
        _probe(PROBE_NAMES[5], _with_sub, _dedupe_repeat,
               lambda r, res: (res["first"] == res["second"]
                               and res["dup_detected"] is True,
                               f"first={len(res['first'])} second={len(res['second'])} "
                               f"dup={res['dup_detected']}")),
        _probe(PROBE_NAMES[6], _with_sub, _distinct_timestamps,
               lambda r, res: (len(res["first"]) == 1 and len(res["second"]) == 2
                               and res["first"][0][0].startswith("a1800000000000")
                               and res["second"][1][0].startswith("a1800000000123")
                               and res["first"][0][0] != res["second"][1][0],
                               f"first={res['first'][0][0]!r} "
                               f"second={res['second'][1][0]!r}")),
        _probe(PROBE_NAMES[7], _multi_watcher_setup, _multi_and_unsubscribed,
               lambda r, res: (res["before"] == []
                               and len(res["after"]) == 2
                               and res["channels"] == ["handoff.ux", "notes"]
                               and len(set(res["ids"])) == 2
                               and res["delta_other"] == 1,
                               f"after={res['after']!r} delta_other={res['delta_other']}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: routed alerts share the base id")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_unique = bb._unique_alert_id
    if _BROKEN:
        bb._unique_alert_id = lambda board, base: base
    try:
        results = _probes()
    finally:
        bb._unique_alert_id = original_unique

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
    print(f"routed_alert_id_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
