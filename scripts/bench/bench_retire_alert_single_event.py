#!/usr/bin/env python3
"""bench_retire_alert_single_event — does retiring an alert by id append one retire event?

    python3 scripts/bench/bench_retire_alert_single_event.py --samples docs/experiments/E-390/raw/samples.jsonl
    python3 scripts/bench/bench_retire_alert_single_event.py --broken   # rule-7 control

Probes:
  1. retiring an alert by id appends exactly one retire event targeting that id with the caller's reason and stores that reason on the marker
  2. retiring a handoff alert by id returns ok true with signals 1, withdraws the waiting signal without altering its stored text or ts, and drops its open handoff ledger entry
  3. retiring an alert by id stops delivery through pending_alerts and pending_handoffs while the session announcement reports the withdrawn signal count
  4. rebuilding from the event log after retiring by alert id reproduces the marker reason and ts, the pending exclusion and the event count with doctor drift in sync
  5. preserved invariant: retiring a source key cited by two waiting handoff signals appends one base retire event plus one marker event per citing alert and reports signals 2 while keeping the key marker's reason
  6. preserved invariant: retiring a handoff channel with two waiting signals appends one base retire event plus one marker event per signal, reports signals 2 and withdraws the channel
  7. preserved invariant: retiring an absent non-alert target appends one marker event carrying its reason with signals 0, while retiring an absent alert id appends one event with signals 0 and its marker
  8. preserved invariant: a retirement appends its session retired announcement once, and repeating retire of the same alert id appends no event and keeps the original marker ts and reason

`--broken` restores the pre-fix expansion that appended a duplicate retire
event for an alert-id target and overwrote the caller's reason on its marker.

The metric is `retire_alert_single_event_accuracy`.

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

THRESHOLD = "retire_alert_single_event_accuracy == 1.0"

PROBE_NAMES = (
    "retiring an alert by id appends exactly one retire event targeting that id with the caller's reason and stores that reason on the marker",
    "retiring a handoff alert by id returns ok true with signals 1, withdraws the waiting signal without altering its stored text or ts, and drops its open handoff ledger entry",
    "retiring an alert by id stops delivery through pending_alerts and pending_handoffs while the session announcement reports the withdrawn signal count",
    "rebuilding from the event log after retiring by alert id reproduces the marker reason and ts, the pending exclusion and the event count with doctor drift in sync",
    "preserved invariant: retiring a source key cited by two waiting handoff signals appends one base retire event plus one marker event per citing alert and reports signals 2 while keeping the key marker's reason",
    "preserved invariant: retiring a handoff channel with two waiting signals appends one base retire event plus one marker event per signal, reports signals 2 and withdraws the channel",
    "preserved invariant: retiring an absent non-alert target appends one marker event carrying its reason with signals 0, while retiring an absent alert id appends one event with signals 0 and its marker",
    "preserved invariant: a retirement appends its session retired announcement once, and repeating retire of the same alert id appends no event and keeps the original marker ts and reason",
)

_BROKEN = False


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retire-alert-single-event-"))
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


def _with_info(root):
    bb.post_alert(str(root), "session", "info", "hello")


def _with_handoff(root):
    bb.post_handoff(str(root), "ux", "a", "note")


def _with_source_key_two_signals(root):
    bb.post_handoff(str(root), "ux", "a", "one")
    bb.post_handoff(str(root), "ux", "a", "two")


def _with_channel_two_signals(root):
    bb.post_handoff(str(root), "ux", "a", "one")
    bb.post_handoff(str(root), "ux", "b", "two")


def _alert_id(root, text):
    for a in bb.read_board(str(root))["alerts"]:
        if a.get("text") == text:
            return a.get("id")
    raise AssertionError(f"alert {text!r} not found")


def _handoff_alert(root):
    alerts = [a for a in bb.read_board(str(root))["alerts"]
              if a.get("kind") == "handoff"]
    return alerts[0]


def _retire_slice(root, fn):
    mark = len(_entries(root))
    ack = fn()
    new = _entries(root)[mark:]
    return ack, [e for e in new if e.get("event") == "retire"], new


def _alert_single_event(root):
    aid = _alert_id(root, "hello")
    ack, retires, new = _retire_slice(
        root, lambda: bb.retire(str(root), aid, reason="by id"))
    return {"aid": aid, "ack": ack, "retires": retires, "new": new,
            "marker": bb.retired_map(str(root)).get(aid)}


def _handoff_marker_and_ledger(root):
    alert = _handoff_alert(root)
    aid = alert["id"]
    before = dict(alert)
    ack, retires, new = _retire_slice(
        root, lambda: bb.retire(str(root), aid, reason="withdrawn"))
    stored = [a for a in bb.read_board(str(root))["alerts"]
              if a.get("id") == aid]
    return {"aid": aid, "before": before, "stored": stored[0] if stored else {},
            "ack": ack, "retires": retires,
            "marker": bb.retired_map(str(root)).get(aid),
            "ledger": dict(bb.read_board(str(root)).get("open_handoffs") or {}),
            "pending": bb.pending_handoffs(str(root), "ux")}


def _delivery_stops(root):
    aid = _handoff_alert(root)["id"]
    ack = bb.retire(str(root), aid, reason="withdrawn")
    retired_alerts = [a for a in bb.pending_alerts(str(root), "session")
                      if a.get("kind") == "retired"]
    return {"aid": aid, "ack": ack,
            "pending_alerts": bb.pending_alerts(str(root), "handoff.ux"),
            "pending_handoffs": bb.pending_handoffs(str(root), "ux"),
            "announcements": [a.get("text", "") for a in retired_alerts]}


def _rebuild_after_retire(root):
    aid = _handoff_alert(root)["id"]
    bb.retire(str(root), aid, reason="by id")
    before_marker = bb.retired_map(str(root)).get(aid)
    before_events = _events(root)
    bb.rebuild(str(root))
    after_marker = bb.retired_map(str(root)).get(aid)
    return {"aid": aid, "before_marker": before_marker,
            "after_marker": after_marker, "before_events": before_events,
            "after_events": _events(root),
            "pending": bb.pending_handoffs(str(root), "ux"),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _source_key_two_signals(root):
    ids = sorted(a["id"] for a in bb.read_board(str(root))["alerts"]
                 if a.get("kind") == "handoff")
    ack, retires, new = _retire_slice(
        root, lambda: bb.retire(str(root), "a", reason="superseded"))
    return {"ids": ids, "ack": ack, "retires": retires,
            "marker": bb.retired_map(str(root)).get("a"),
            "pending": bb.pending_handoffs(str(root), "ux")}


def _channel_two_signals(root):
    ids = sorted(a["id"] for a in bb.read_board(str(root))["alerts"]
                 if a.get("kind") == "handoff")
    ack, retires, new = _retire_slice(
        root, lambda: bb.retire(str(root), "handoff.ux", reason="handled"))
    return {"ids": ids, "ack": ack, "retires": retires,
            "marker": bb.retired_map(str(root)).get("handoff.ux"),
            "pending": bb.pending_handoffs(str(root), "ux"),
            "channels": bb.pending_handoff_channels(str(root))}


def _absent_targets(root):
    ack_key, retires_key, _ = _retire_slice(
        root, lambda: bb.retire(str(root), "never.key", reason="gone"))
    ack_alert, retires_alert, _ = _retire_slice(
        root, lambda: bb.retire(str(root), "m0000000000000",
                                reason="ghost"))
    markers = bb.retired_map(str(root))
    return {"ack_key": ack_key, "retires_key": retires_key,
            "ack_alert": ack_alert, "retires_alert": retires_alert,
            "key_marker": markers.get("never.key"),
            "alert_marker": markers.get("m0000000000000")}


def _announcement_and_repeat(root):
    aid = _alert_id(root, "hello")
    bb.retire(str(root), aid, reason="first")
    marker = bb.retired_map(str(root)).get(aid)
    retired_count = len([a for a in bb.pending_alerts(str(root), "session")
                         if a.get("kind") == "retired"])
    mark = _events(root)
    ack = bb.retire(str(root), aid, reason="second")
    delta = _events(root) - mark
    retired_after = len([a for a in bb.pending_alerts(str(root), "session")
                         if a.get("kind") == "retired"])
    return {"aid": aid, "marker": marker,
            "marker_after": bb.retired_map(str(root)).get(aid),
            "ack": ack, "delta": delta, "retired_count": retired_count,
            "retired_after": retired_after}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _with_info, _alert_single_event,
               lambda r, res: (len(res["retires"]) == 1
                               and res["retires"][0].get("target") == res["aid"]
                               and res["retires"][0].get("reason") == "by id"
                               and res["marker"] is not None
                               and res["marker"].get("reason") == "by id"
                               and res["marker"].get("ts") == res["retires"][0].get("ts")
                               and res["ack"].get("ok") is True
                               and res["ack"].get("signals") == 1,
                               f"retires={[e.get('reason') for e in res['retires']]!r} "
                               f"marker={res['marker']!r}")),
        _probe(PROBE_NAMES[1], _with_handoff, _handoff_marker_and_ledger,
               lambda r, res: (res["ack"].get("ok") is True
                               and res["ack"].get("signals") == 1
                               and res["stored"].get("text") == res["before"].get("text")
                               and res["stored"].get("ts") == res["before"].get("ts")
                               and res["pending"] == []
                               and "ux" not in res["ledger"]
                               and res["marker"].get("reason") == "withdrawn",
                               f"marker={res['marker']!r} pending={len(res['pending'])} "
                               f"ledger={res['ledger']!r}")),
        _probe(PROBE_NAMES[2], _with_handoff, _delivery_stops,
               lambda r, res: (res["ack"].get("signals") == 1
                               and res["pending_alerts"] == []
                               and res["pending_handoffs"] == []
                               and len(res["announcements"]) == 1
                               and "1 waiting signal" in res["announcements"][0]
                               and "withdrawn" in res["announcements"][0],
                               f"pending_alerts={len(res['pending_alerts'])} "
                               f"announcements={res['announcements']!r}")),
        _probe(PROBE_NAMES[3], _with_handoff, _rebuild_after_retire,
               lambda r, res: (res["before_marker"] == res["after_marker"]
                               and res["after_marker"].get("reason") == "by id"
                               and res["before_events"] == res["after_events"]
                               and res["pending"] == []
                               and res["drift"] is True,
                               f"marker={res['after_marker']!r} "
                               f"events={res['before_events']}/{res['after_events']} "
                               f"drift={res['drift']!r}")),
        _probe(PROBE_NAMES[4], _with_source_key_two_signals, _source_key_two_signals,
               lambda r, res: (len(res["retires"]) == 3
                               and sorted(e.get("target") for e in res["retires"])
                               == sorted(["a", *res["ids"]])
                               and res["ack"].get("signals") == 2
                               and res["marker"].get("reason") == "superseded"
                               and res["pending"] == [],
                               f"retires={[e.get('target') for e in res['retires']]!r} "
                               f"signals={res['ack'].get('signals')!r}")),
        _probe(PROBE_NAMES[5], _with_channel_two_signals, _channel_two_signals,
               lambda r, res: (len(res["retires"]) == 3
                               and sorted(e.get("target") for e in res["retires"])
                               == sorted(["handoff.ux", *res["ids"]])
                               and res["ack"].get("signals") == 2
                               and res["marker"].get("reason") == "handled"
                               and res["pending"] == []
                               and res["channels"].get("ux") is None,
                               f"retires={len(res['retires'])} "
                               f"signals={res['ack'].get('signals')!r} "
                               f"channels={res['channels']!r}")),
        _probe(PROBE_NAMES[6], lambda r: None, _absent_targets,
               lambda r, res: (len(res["retires_key"]) == 1
                               and res["retires_key"][0].get("target") == "never.key"
                               and res["retires_key"][0].get("reason") == "gone"
                               and res["ack_key"].get("signals") == 0
                               and res["key_marker"].get("reason") == "gone"
                               and len(res["retires_alert"]) == 1
                               and res["retires_alert"][0].get("target") == "m0000000000000"
                               and res["retires_alert"][0].get("reason") == "ghost"
                               and res["ack_alert"].get("signals") == 0
                               and res["alert_marker"].get("reason") == "ghost",
                               f"key_retires={len(res['retires_key'])} "
                               f"alert_retires={len(res['retires_alert'])}")),
        _probe(PROBE_NAMES[7], _with_info, _announcement_and_repeat,
               lambda r, res: (res["retired_count"] == 1
                               and res["retired_after"] == 1
                               and res["marker"] is not None
                               and res["marker_after"] == res["marker"]
                               and res["ack"].get("duplicate") is True
                               and res["delta"] == 0,
                               f"retired={res['retired_count']}/{res['retired_after']} "
                               f"delta={res['delta']} duplicate={res['ack'].get('duplicate')}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: alert-id retirement appends a duplicate retire event")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_events = bb._retire_events
    if _BROKEN:
        def _pre_fix_retire_events(board, target, reason, ts=None):
            t = str(target or "").strip()[:200]
            if not t:
                return []
            now = float(ts if ts is not None else bb.time.time())
            events = [{"event": "retire", "target": t,
                       "reason": str(reason)[:bb.MAX_ALERT_TEXT], "ts": now}]
            for aid in bb._retire_targets(board, t):
                events.append({"event": "retire", "target": aid,
                               "reason": str(f"retired with {t}")[:bb.MAX_ALERT_TEXT],
                               "ts": now})
            return events

        bb._retire_events = _pre_fix_retire_events
    try:
        results = _probes()
    finally:
        bb._retire_events = original_events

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
    print(f"retire_alert_single_event_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
