#!/usr/bin/env python3
"""bench_noop_snapshot_write — does a no-op mutation avoid rewriting the snapshot?

    python3 scripts/bench/bench_noop_snapshot_write.py --samples docs/experiments/E-394/raw/samples.jsonl
    python3 scripts/bench/bench_noop_snapshot_write.py --broken   # rule-7 control

Probes:
  1. a repeated identical subscribe appends no event, leaves board.updated and the snapshot bytes unchanged
  2. a no-op canvas_set and canvas_create of an existing canvas leave board.updated and snapshot bytes unchanged
  3. repeated retire, forget of an absent key and set_hot on the same focus or absent key leave board.updated and snapshot bytes unchanged
  4. no-op list_remove, list_clear on an empty list and a same-focus set_hot leave board.updated and snapshot bytes unchanged on the no-op calls
  5. a real mutation after a run of no-op calls appends its event, advances board.updated and rewrites the snapshot
  6. an expired handoff signal older than TTL is still dropped and persisted when it is cleaned up during an otherwise no-op subscribe call
  7. rebuilding from the event log after the no-op calls reproduces the board with doctor drift in sync and the original updated timestamp
  8. preserved invariant: no-op calls still return their documented ack shapes and leave keys, canvases, subscriptions, retired markers and alerts unchanged

`--broken` disables the event-delta snapshot guard so every mutation rewrites
the snapshot and advances board.updated, as the pre-fix path did.

The metric is `noop_snapshot_write_accuracy`.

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
import types

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402

THRESHOLD = "noop_snapshot_write_accuracy == 1.0"

PROBE_NAMES = (
    "a repeated identical subscribe appends no event, leaves board.updated and the snapshot bytes unchanged",
    "a no-op canvas_set and canvas_create of an existing canvas leave board.updated and snapshot bytes unchanged",
    "repeated retire, forget of an absent key and set_hot on the same focus or absent key leave board.updated and snapshot bytes unchanged",
    "no-op list_remove, list_clear on an empty list and a same-focus set_hot leave board.updated and snapshot bytes unchanged on the no-op calls",
    "a real mutation after a run of no-op calls appends its event, advances board.updated and rewrites the snapshot",
    "an expired handoff signal older than TTL is still dropped and persisted when it is cleaned up during an otherwise no-op subscribe call",
    "rebuilding from the event log after the no-op calls reproduces the board with doctor drift in sync and the original updated timestamp",
    "preserved invariant: no-op calls still return their documented ack shapes and leave keys, canvases, subscriptions, retired markers and alerts unchanged",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _snap_bytes(root) -> bytes:
    path = pathlib.Path(bb.board_paths(str(root))["snapshot"])
    return path.read_bytes() if path.exists() else b""


def _updated(root) -> float:
    return bb.read_board(str(root))["updated"]


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="noop-snapshot-write-"))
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


def _seeded(root):
    bb.write_key(str(root), "k", "v", type_="state")
    bb.subscribe(str(root), "w", "k*")
    bb.canvas_create(str(root), "c")
    bb.canvas_set(str(root), "c", "A", "x", x=1, y=2)
    bb.list_add(str(root), "L", "one")
    bb.retire(str(root), "old", reason="gone")


def _empty_list(root):
    bb.write_key(str(root), "k", "v")
    bb.list_clear(str(root), "L")


def _noop_subscribe(root):
    n = _events(root)
    u = _updated(root)
    snap = _snap_bytes(root)
    ack = bb.subscribe(str(root), "w", "k*")
    return {"ack": ack, "delta": _events(root) - n,
            "updated_same": _updated(root) == u,
            "snap_same": _snap_bytes(root) == snap}


def _noop_canvas(root):
    n = _events(root)
    u = _updated(root)
    snap = _snap_bytes(root)
    a = bb.canvas_set(str(root), "c", "A", "x", x=1, y=2)
    b = bb.canvas_create(str(root), "c")
    return {"a": a, "b": b, "delta": _events(root) - n,
            "updated_same": _updated(root) == u,
            "snap_same": _snap_bytes(root) == snap}


def _noop_retire_forget_hot(root):
    n = _events(root)
    u = _updated(root)
    snap = _snap_bytes(root)
    a = bb.retire(str(root), "old", reason="again")
    b = bb.forget_key(str(root), "never.key")
    c = bb.set_hot(str(root), "missing")
    d = bb.set_hot(str(root), None)
    return {"a": a, "b": b, "c": c, "d": d, "delta": _events(root) - n,
            "updated_same": _updated(root) == u,
            "snap_same": _snap_bytes(root) == snap}


def _noop_list_focus(root):
    n = _events(root)
    u = _updated(root)
    snap = _snap_bytes(root)
    a = bb.list_remove(str(root), "L", item="absent")
    bb.list_clear(str(root), "L")
    mark = _updated(root)
    b = bb.list_clear(str(root), "L")
    c = bb.list_remove(str(root), "L", index=0)
    return {"a": a, "b": b, "c": c, "delta": _events(root) - n,
            "updated_same": mark,
            "snap_same": _snap_bytes(root) == snap,
            "before_noop_updated": u}


def _real_after_noops(root):
    bb.subscribe(str(root), "w", "k*")
    bb.canvas_set(str(root), "c", "A", "x", x=1, y=2)
    bb.retire(str(root), "old", reason="again")
    u0 = _updated(root)
    n0 = _events(root)
    snap0 = _snap_bytes(root)
    ack = bb.write_key(str(root), "fresh", "v2", type_="state")
    return {"ack": ack, "delta": _events(root) - n0,
            "updated_advanced": _updated(root) > u0,
            "snap_changed": _snap_bytes(root) != snap0,
            "value": bb.read_board(str(root))["keys"]["fresh"]["value"]}


def _stale_handoff(root):
    bb.subscribe(str(root), "w", "k*")
    bb.post_handoff(str(root), "ux", "src", "old note")
    old_ts = bb.time.time() - bb.HANDOFF_SIGNAL_TTL_SECONDS - 100.0
    paths = bb.board_paths(str(root))
    snap_path = pathlib.Path(paths["snapshot"])
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    for alert in snap.get("alerts", []):
        if alert.get("kind") == "handoff":
            alert["ts"] = old_ts
    for entries in (snap.get("open_handoffs") or {}).values():
        for entry in entries:
            if isinstance(entry, list) and len(entry) >= 2:
                entry[1] = old_ts
    snap_path.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    events_path = pathlib.Path(paths["events"])
    rows = []
    for line in events_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        ev = json.loads(line)
        if ev.get("kind") == "handoff" and ev.get("event") == "alert":
            ev["ts"] = old_ts
        rows.append(json.dumps(ev, ensure_ascii=False))
    events_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return {"old_ts": old_ts}


def _stale_cleanup(root):
    before = [a.get("id") for a in bb.read_board(str(root))["alerts"]]
    u = _updated(root)
    snap = _snap_bytes(root)
    ack = bb.subscribe(str(root), "w", "k*")
    board = bb.read_board(str(root))
    return {"ack": ack, "len_before": len(before), "before": before,
            "after": [a.get("id") for a in board["alerts"]],
            "open": dict(board.get("open_handoffs") or {}),
            "updated_advanced": board["updated"] > u,
            "snap_changed": _snap_bytes(str(root)) != snap}


def _replay_after_noops(root):
    u = _updated(root)
    n = _events(root)
    bb.subscribe(str(root), "w", "k*")
    bb.canvas_set(str(root), "c", "A", "x", x=1, y=2)
    bb.retire(str(root), "old", reason="again")
    bb.forget_key(str(root), "never.key")
    bb.list_remove(str(root), "L", item="absent")
    before = bb.read_board(str(root))
    stamps = [e.get("ts", 0.0) for e in
              bb.event_entries(bb.board_paths(str(root)))]
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"u": u, "n": n, "before": before, "after": after,
            "events_after": _events(str(root)),
            "max_ts": max(stamps),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _ack_shapes(root):
    before_board = bb.read_board(str(root))
    keys_before = {"k": before_board["keys"]["k"]}
    cells_before = bb.read_canvas(str(root), "c")["cells"]
    subs_before = list(before_board["subscriptions"])
    retired_before = dict(before_board["retired"])
    alerts_before = list(before_board["alerts"])
    a = bb.subscribe(str(root), "w", "k*")
    b = bb.canvas_set(str(root), "c", "A", "x", x=1, y=2)
    c = bb.retire(str(root), "old", reason="again")
    d = bb.forget_key(str(root), "never.key")
    e = bb.list_remove(str(root), "L", item="absent")
    f = bb.set_hot(str(root), None)
    after_board = bb.read_board(str(root))
    return {"a": a, "b": b, "c": c, "d": d, "e": e, "f": f,
            "keys_same": {"k": after_board["keys"]["k"]} == keys_before,
            "cells_same": bb.read_canvas(str(root), "c")["cells"] == cells_before,
            "subs_same": list(after_board["subscriptions"]) == subs_before,
            "retired_same": dict(after_board["retired"]) == retired_before,
            "alerts_same": list(after_board["alerts"]) == alerts_before}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _seeded, _noop_subscribe,
               lambda r, res: (res["ack"].get("created") is False
                               and res["delta"] == 0
                               and res["updated_same"]
                               and res["snap_same"],
                               f"ack={res['ack']} delta={res['delta']} "
                               f"updated_same={res['updated_same']} "
                               f"snap_same={res['snap_same']}")),
        _probe(PROBE_NAMES[1], _seeded, _noop_canvas,
               lambda r, res: (res["a"].get("cells") == 1
                               and res["b"].get("existed") is True
                               and res["delta"] == 0
                               and res["updated_same"]
                               and res["snap_same"],
                               f"a={res['a']} b={res['b']} delta={res['delta']} "
                               f"updated_same={res['updated_same']} "
                               f"snap_same={res['snap_same']}")),
        _probe(PROBE_NAMES[2], _seeded, _noop_retire_forget_hot,
               lambda r, res: (res["a"].get("duplicate") is True
                               and res["b"].get("removed") is False
                               and res["c"].get("hot") is None
                               and res["d"].get("hot") is None
                               and res["delta"] == 0
                               and res["updated_same"]
                               and res["snap_same"],
                               f"delta={res['delta']} "
                               f"updated_same={res['updated_same']} "
                               f"snap_same={res['snap_same']}")),
        _probe(PROBE_NAMES[3], _empty_list, _noop_list_focus,
               lambda r, res: (res["a"].get("ok") is True
                               and res["b"].get("cleared") == 0
                               and res["c"].get("ok") is True
                               and res["snap_same"]
                               and res["delta"] == 0,
                               f"a={res['a']} b={res['b']} c={res['c']} "
                               f"delta={res['delta']} snap_same={res['snap_same']}")),
        _probe(PROBE_NAMES[4], _seeded, _real_after_noops,
               lambda r, res: (res["ack"].get("ok") is True
                               and res["delta"] == 1
                               and res["updated_advanced"]
                               and res["snap_changed"]
                               and res["value"] == "v2",
                               f"delta={res['delta']} "
                               f"updated_advanced={res['updated_advanced']} "
                               f"snap_changed={res['snap_changed']} "
                               f"value={res['value']!r}")),
        _probe(PROBE_NAMES[5], _stale_handoff, _stale_cleanup,
               lambda r, res: (res["len_before"] == 1
                               and len(res["after"]) == 0
                               and res["open"] == {}
                               and res["updated_advanced"]
                               and res["snap_changed"]
                               and res["ack"].get("created") is False,
                               f"before={res['before']!r} after={res['after']!r} "
                               f"open={res['open']!r} "
                               f"updated_advanced={res['updated_advanced']} "
                               f"snap_changed={res['snap_changed']}")),
        _probe(PROBE_NAMES[6], _seeded, _replay_after_noops,
               lambda r, res: (res["events_after"] == res["n"]
                               and res["after"]["updated"] == res["max_ts"]
                               and res["drift"] is True
                               and res["after"]["keys"] == res["before"]["keys"]
                               and res["after"]["canvases"] == res["before"]["canvases"]
                               and res["after"]["subscriptions"] == res["before"]["subscriptions"]
                               and res["after"]["retired"] == res["before"]["retired"],
                               f"events={res['n']}/{res['events_after']} "
                               f"max_ts={res['max_ts']}/{res['after']['updated']} "
                               f"drift={res['drift']!r}")),
        _probe(PROBE_NAMES[7], _seeded, _ack_shapes,
               lambda r, res: (res["a"].get("ok") is True
                               and res["b"].get("ok") is True
                               and res["c"].get("duplicate") is True
                               and res["d"].get("removed") is False
                               and res["e"].get("removed") == 0
                               and res["f"].get("hot") is None
                               and res["keys_same"]
                               and res["cells_same"]
                               and res["subs_same"]
                               and res["retired_same"]
                               and res["alerts_same"],
                               f"keys={res['keys_same']} cells={res['cells_same']} "
                               f"subs={res['subs_same']} retired={res['retired_same']} "
                               f"alerts={res['alerts_same']}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: no-op mutations rewrite the snapshot and advance updated")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_changed = bb._mutation_changed
    if _BROKEN:
        bb._mutation_changed = lambda paths, marker, cleanup_changed=False: True
    try:
        results = _probes()
    finally:
        bb._mutation_changed = original_changed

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
    print(f"noop_snapshot_write_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
