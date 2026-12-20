#!/usr/bin/env python3
"""bench_empty_watcher_noop — does recording an empty watcher append a dead event?

    python3 scripts/bench/bench_empty_watcher_noop.py --samples docs/experiments/E-387/raw/samples.jsonl
    python3 scripts/bench/bench_empty_watcher_noop.py --broken   # rule-7 control

Probes:
  1. record_watcher with an empty string returns ok false and appends no event
  2. record_watcher with a whitespace-only string returns ok false and appends no event
  3. repeated blank watcher calls leave the board watchers plane, event count and rebuild drift unchanged
  4. a named watcher returns ok true with its stripped name, appends one event and appears in the watchers plane
  5. a repeated named watcher refreshes its timestamp without adding a duplicate watcher entry
  6. the watcher plane survives snapshot loss via event-log replay with the same watcher set and timestamp and doctor drift in sync
  7. preserved invariant: a hot write still stamps its owning stage watcher next to a recorded watcher and bridge keys stamp none
  8. preserved invariant: watcher cap eviction at MAX_WATCHERS drops oldest watchers first, keeps the newest entries and replays identically after rebuild

`--broken` disables blank-watcher validation so empty watchers append dead
watch events, as the pre-fix path did.

The metric is `empty_watcher_noop_accuracy`.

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
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402

THRESHOLD = "empty_watcher_noop_accuracy == 1.0"

PROBE_NAMES = (
    "record_watcher with an empty string returns ok false and appends no event",
    "record_watcher with a whitespace-only string returns ok false and appends no event",
    "repeated blank watcher calls leave the board watchers plane, event count and rebuild drift unchanged",
    "a named watcher returns ok true with its stripped name, appends one event and appears in the watchers plane",
    "a repeated named watcher refreshes its timestamp without adding a duplicate watcher entry",
    "the watcher plane survives snapshot loss via event-log replay with the same watcher set and timestamp and doctor drift in sync",
    "preserved invariant: a hot write still stamps its owning stage watcher next to a recorded watcher and bridge keys stamp none",
    "preserved invariant: watcher cap eviction at MAX_WATCHERS drops oldest watchers first, keeps the newest entries and replays identically after rebuild",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="empty-watcher-noop-"))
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


def _noop_setup(root):
    pass


def _with_named(root):
    bb.record_watcher(str(root), "w")


def _with_watchers(root):
    bb.record_watcher(str(root), "w1")


def _delta(root, fn):
    mark = _events(root)
    ack = fn()
    return {"delta": _events(root) - mark, "ack": ack}


def _blank_once(root, value):
    return _delta(root, lambda: bb.record_watcher(str(root), value))


def _blank_repeated(root):
    board_before = bb.read_board(str(root))
    mark = _events(root)
    a = bb.record_watcher(str(root), "")
    b = bb.record_watcher(str(root), "   ")
    events_after = _events(str(root))
    bb.rebuild(str(root))
    board_after = bb.read_board(str(root))
    return {"a": a, "b": b, "delta": events_after - mark,
            "watchers_before": dict(board_before["watchers"]),
            "watchers_after": dict(board_after["watchers"]),
            "events_after": events_after,
            "post_rebuild_events": _events(str(root)),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _named(root):
    mark = _events(root)
    ack = bb.record_watcher(str(root), "  worker  ")
    board = bb.read_board(str(root))
    return {"delta": _events(root) - mark, "ack": ack,
            "watchers": dict(board["watchers"])}


def _repeat_named(root):
    before = dict(bb.read_board(str(root))["watchers"])
    time.sleep(0.01)
    mark = _events(root)
    ack = bb.record_watcher(str(root), "w1")
    after = dict(bb.read_board(str(root))["watchers"])
    return {"before": before, "after": after, "ack": ack,
            "delta": _events(root) - mark}


def _rebuild_replay(root):
    before = dict(bb.read_board(str(root))["watchers"])
    snap = pathlib.Path(bb.board_paths(str(root))["snapshot"])
    if snap.exists():
        snap.unlink()
    bb.rebuild(str(root))
    after = dict(bb.read_board(str(root))["watchers"])
    return {"before": before, "after": after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _hot_write_stamp(root):
    ack = bb.write_key(str(root), "prd.acme", "PRD v1", type_="state", hot=True)
    board = bb.read_board(str(root))
    bridge = bb.write_key(str(root), "scope", "src/**", type_="state", hot=True)
    board2 = bb.read_board(str(root))
    return {"ack": ack, "watchers": sorted(board["watchers"]),
            "bridge_watchers": bridge.get("watchers"),
            "watchers_after": sorted(board2["watchers"])}


def _cap_eviction(root):
    for i in range(bb.MAX_WATCHERS + 3):
        bb.record_watcher(str(root), f"w{i:02d}")
    before = dict(bb.read_board(str(root))["watchers"])
    bb.rebuild(str(root))
    after = dict(bb.read_board(str(root))["watchers"])
    return {"before": before, "after": after,
            "count": len(after),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _noop_setup,
               lambda r: _blank_once(r, ""),
               lambda r, res: (res["delta"] == 0
                               and res["ack"].get("ok") is False
                               and "error" in res["ack"],
                               f"delta={res['delta']} ack={res['ack']}")),
        _probe(PROBE_NAMES[1], _noop_setup,
               lambda r: _blank_once(r, "   "),
               lambda r, res: (res["delta"] == 0
                               and res["ack"].get("ok") is False
                               and "error" in res["ack"],
                               f"delta={res['delta']} ack={res['ack']}")),
        _probe(PROBE_NAMES[2], _with_watchers, _blank_repeated,
               lambda r, res: (res["delta"] == 0
                               and res["a"].get("ok") is False
                               and res["b"].get("ok") is False
                               and res["watchers_before"] == res["watchers_after"]
                               and res["post_rebuild_events"] == res["events_after"]
                               and res["drift"] is True,
                               f"delta={res['delta']} drift={res['drift']!r}")),
        _probe(PROBE_NAMES[3], _noop_setup, _named,
               lambda r, res: (res["delta"] == 1
                               and res["ack"].get("ok") is True
                               and res["ack"].get("watcher") == "worker"
                               and list(res["watchers"]) == ["worker"],
                               f"delta={res['delta']} ack={res['ack']} watchers={list(res['watchers'])!r}")),
        _probe(PROBE_NAMES[4], _with_watchers, _repeat_named,
               lambda r, res: (res["delta"] == 1
                               and list(res["after"]) == ["w1"]
                               and res["after"]["w1"] > res["before"]["w1"],
                               f"delta={res['delta']} keys={list(res['after'])!r} "
                               f"ts_changed={res['after'].get('w1', 0) > res['before'].get('w1', 0)}")),
        _probe(PROBE_NAMES[5], _with_watchers, _rebuild_replay,
               lambda r, res: (res["after"] == res["before"]
                               and list(res["after"]) == ["w1"]
                               and res["drift"] is True,
                               f"same={res['after'] == res['before']} drift={res['drift']!r}")),
        _probe(PROBE_NAMES[6], _with_watchers, _hot_write_stamp,
               lambda r, res: ("prd" in res["watchers"]
                               and res["watchers"] == ["prd", "w1"]
                               and res["bridge_watchers"] is None
                               and res["watchers_after"] == ["prd", "w1"],
                               f"watchers={res['watchers']!r} bridge={res['bridge_watchers']!r}")),
        _probe(PROBE_NAMES[7], _noop_setup, _cap_eviction,
               lambda r, res: (res["count"] == bb.MAX_WATCHERS
                               and res["after"] == res["before"]
                               and f"w{bb.MAX_WATCHERS + 2:02d}" in res["after"]
                               and "w00" not in res["after"]
                               and "w01" not in res["after"]
                               and "w02" not in res["after"]
                               and res["drift"] is True,
                               f"count={res['count']} drift={res['drift']!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: blank watchers append dead watch events")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_guard = bb._noop_event_guard
    original_record = bb.record_watcher
    if _BROKEN:
        # Restore the pre-fix path: record_watcher accepted a blank name and
        # appended the fold-ignored watch event.
        def _pre_fix_record_watcher(project_root, watcher):
            event = {"event": "watch", "watcher": str(watcher).strip()[:100],
                     "ts": bb.time.time()}

            def mut(board):
                bb._append_event(bb.board_paths(project_root), event)
                bb._apply_event(board, event)
                return board, {"ok": True, "watcher": event["watcher"]}

            return bb._mutate(project_root, mut)

        bb.record_watcher = _pre_fix_record_watcher
    try:
        results = _probes()
    finally:
        bb._noop_event_guard = original_guard
        bb.record_watcher = original_record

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
    print(f"empty_watcher_noop_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
