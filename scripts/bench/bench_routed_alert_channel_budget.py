#!/usr/bin/env python3
"""bench_routed_alert_channel_budget — do routed alerts use the channel text budget?

    python3 scripts/bench/bench_routed_alert_channel_budget.py --samples docs/experiments/E-428/raw/samples.jsonl
    python3 scripts/bench/bench_routed_alert_channel_budget.py --broken   # rule-7 control

Probes:
  1. an overlong routed alert on a non-handoff channel caps its event and stored alert at MAX_ALERT_TEXT
  2. repeated identical overlong mutations on a non-handoff channel dedupe to one alert and one event
  3. an overlong routed alert on a handoff channel keeps MAX_HANDOFF_TEXT in its event and stored alert
  4. subscriptions on one pattern for different channels receive their own per-channel text budgets
  5. snapshot loss replays the bounded routed alert identically and dedup survives with doctor drift in sync
  6. preserved invariant: short routed alerts on non-handoff and handoff channels keep exact text and dedupe
  7. preserved invariant: repeated identical handoff-channel routed mutations dedupe to one long-text alert
  8. preserved invariant: direct post_alert applies the same non-handoff and handoff text budgets

`--broken` restores the pre-fix routed-alert cap that cuts every channel at
MAX_HANDOFF_TEXT, letting the event text outrun the stored non-handoff alert
and defeating dedup after truncation.

The metric is `routed_alert_channel_budget_accuracy`.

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

THRESHOLD = "routed_alert_channel_budget_accuracy == 1.0"

PROBE_NAMES = (
    "an overlong routed alert on a non-handoff channel caps its event and stored alert at MAX_ALERT_TEXT",
    "repeated identical overlong mutations on a non-handoff channel dedupe to one alert and one event",
    "an overlong routed alert on a handoff channel keeps MAX_HANDOFF_TEXT in its event and stored alert",
    "subscriptions on one pattern for different channels receive their own per-channel text budgets",
    "snapshot loss replays the bounded routed alert identically and dedup survives with doctor drift in sync",
    "preserved invariant: short routed alerts on non-handoff and handoff channels keep exact text and dedupe",
    "preserved invariant: repeated identical handoff-channel routed mutations dedupe to one long-text alert",
    "preserved invariant: direct post_alert applies the same non-handoff and handoff text budgets",
)

_BROKEN = False

_PRODUCT_ROUTE = bb._route_alerts

_LONG_KEY = "K" * 200


def _legacy_route_alerts(paths, board, match, kind, text):
    text = str(text)[:bb.MAX_HANDOFF_TEXT]
    for sub in board["subscriptions"]:
        try:
            hit = bb.fnmatch.fnmatchcase(match, sub["pattern"])
        except Exception:
            hit = False
        if not hit:
            continue
        channel = sub.get("channel", "session")
        if not bb._alert_channel_allowed(board, channel):
            continue
        if any(bb._alert_is_duplicate(board, al, channel, kind, text)
               for al in board["alerts"]):
            continue
        base_id = (f"a{int(bb.time.time() * 1000):013d}"
                   f"{len(board['alerts']) % 1000:03d}")
        ev = {"event": "alert", "channel": channel, "kind": kind, "text": text,
              "id": bb._unique_alert_id(board, base_id),
              "ts": bb.time.time()}
        bb._append_event(paths, ev)
        bb._apply_event(board, ev)


def _install_control():
    bb._route_alerts = _legacy_route_alerts if _BROKEN else _PRODUCT_ROUTE


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _alerts(root, channel: str) -> list[dict]:
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == channel]


def _alert_events(root, channel: str) -> list[dict]:
    return [e for e in _entries(root)
            if e.get("event") == "alert" and e.get("channel") == channel]


def _probe(name: str, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="routed-alert-budget-"))
    try:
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


def _a1(root):
    bb.subscribe(str(root), "w", "K*", channel="notes")
    bb.write_key(str(root), _LONG_KEY, "v")
    return {"alerts": _alerts(root, "notes"),
            "events": _alert_events(root, "notes")}


def _a2(root):
    bb.subscribe(str(root), "w", "K*", channel="notes")
    for i in range(3):
        bb.write_key(str(root), _LONG_KEY, f"v{i}")
    return {"alerts": _alerts(root, "notes"),
            "events": _alert_events(root, "notes"),
            "pending": bb.pending_alerts(str(root), "notes")}


def _a3(root):
    bb.subscribe(str(root), "w", "K*", channel="handoff.dev")
    bb.write_key(str(root), _LONG_KEY, "v")
    return {"alerts": _alerts(root, "handoff.dev"),
            "events": _alert_events(root, "handoff.dev")}


def _a4(root):
    bb.subscribe(str(root), "w", "K*", channel="notes")
    bb.subscribe(str(root), "w", "K*", channel="handoff.dev")
    bb.write_key(str(root), _LONG_KEY, "v")
    return {"notes_alerts": _alerts(root, "notes"),
            "notes_events": _alert_events(root, "notes"),
            "handoff_alerts": _alerts(root, "handoff.dev"),
            "handoff_events": _alert_events(root, "handoff.dev")}


def _a5(root):
    bb.subscribe(str(root), "w", "K*", channel="notes")
    bb.write_key(str(root), _LONG_KEY, "v1")
    before_alerts = _alerts(root, "notes")
    before_events = _alert_events(root, "notes")
    snapshot = pathlib.Path(bb.board_paths(str(root))["snapshot"])
    snapshot.unlink()
    replayed = bb.read_board(str(root))["alerts"]
    bb.write_key(str(root), _LONG_KEY, "v2")
    return {"before_alerts": before_alerts, "before_events": before_events,
            "replayed": [a for a in replayed if a.get("channel") == "notes"],
            "after_alerts": _alerts(root, "notes"),
            "after_events": _alert_events(root, "notes"),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a6(root):
    bb.subscribe(str(root), "w", "short*", channel="notes")
    bb.subscribe(str(root), "w", "short*", channel="handoff.dev")
    bb.write_key(str(root), "shortkey", "v1")
    bb.write_key(str(root), "shortkey", "v2")
    return {"notes_alerts": _alerts(root, "notes"),
            "notes_events": _alert_events(root, "notes"),
            "handoff_alerts": _alerts(root, "handoff.dev"),
            "handoff_events": _alert_events(root, "handoff.dev")}


def _a7(root):
    bb.subscribe(str(root), "w", "K*", channel="handoff.dev")
    for i in range(3):
        bb.write_key(str(root), _LONG_KEY, f"v{i}")
    return {"alerts": _alerts(root, "handoff.dev"),
            "events": _alert_events(root, "handoff.dev"),
            "pending": bb.pending_alerts(str(root), "handoff.dev")}


def _a8(root):
    notes = bb.post_alert(str(root), "notes", "info", "N" * 500)
    handoff = bb.post_alert(str(root), "handoff.dev", "info", "H" * 1200)
    return {"notes": notes, "handoff": handoff,
            "notes_alerts": _alerts(root, "notes"),
            "notes_events": _alert_events(root, "notes"),
            "handoff_alerts": _alerts(root, "handoff.dev"),
            "handoff_events": _alert_events(root, "handoff.dev")}


def _bounded_pair_ok(alerts, events):
    return (len(alerts) == 1 and len(events) == 1
            and len(alerts[0]["text"]) == bb.MAX_ALERT_TEXT
            and events[0]["text"] == alerts[0]["text"])


def _handoff_pair_ok(alerts, events):
    return (len(alerts) == 1 and len(events) == 1
            and len(alerts[0]["text"]) == bb.MAX_HANDOFF_TEXT
            and events[0]["text"] == alerts[0]["text"])


def _short_pair_ok(alerts, events, expected):
    return (len(alerts) == 1 and len(events) == 1
            and alerts[0]["text"] == expected
            and events[0]["text"] == expected)


CHECKS = (
    lambda root, r: (
        len(r["alerts"]) == 1 and len(r["events"]) == 1
        and len(r["alerts"][0]["text"]) == bb.MAX_ALERT_TEXT
        and r["events"][0]["text"] == r["alerts"][0]["text"],
        f"alerts={[(a['channel'], len(a['text'])) for a in r['alerts']]} "
        f"events={[(e['channel'], len(e['text'])) for e in r['events']]} "
        f"cap={bb.MAX_ALERT_TEXT}/{bb.MAX_HANDOFF_TEXT}",
    ),
    lambda root, r: (
        len(r["alerts"]) == 1 and len(r["events"]) == 1
        and len(r["pending"]) == 1
        and len(r["alerts"][0]["text"]) == bb.MAX_ALERT_TEXT
        and r["events"][0]["text"] == r["alerts"][0]["text"],
        f"alerts={len(r['alerts'])} events={len(r['events'])} "
        f"pending={len(r['pending'])} "
        f"lens={[len(a['text']) for a in r['alerts']]}/"
        f"{[len(e['text']) for e in r['events']]}",
    ),
    lambda root, r: (
        len(r["alerts"]) == 1 and len(r["events"]) == 1
        and len(r["alerts"][0]["text"]) == 221
        and r["events"][0]["text"] == r["alerts"][0]["text"]
        and len(r["alerts"][0]["text"]) > bb.MAX_ALERT_TEXT
        and len(r["alerts"][0]["text"]) <= bb.MAX_HANDOFF_TEXT,
        f"alerts={[(a['channel'], len(a['text'])) for a in r['alerts']]} "
        f"events={[(e['channel'], len(e['text'])) for e in r['events']]}",
    ),
    lambda root, r: (
        len(r["notes_alerts"]) == 1 and len(r["notes_events"]) == 1
        and len(r["notes_alerts"][0]["text"]) == bb.MAX_ALERT_TEXT
        and r["notes_events"][0]["text"] == r["notes_alerts"][0]["text"]
        and len(r["handoff_alerts"]) == 1 and len(r["handoff_events"]) == 1
        and len(r["handoff_alerts"][0]["text"]) == 221
        and r["handoff_events"][0]["text"] == r["handoff_alerts"][0]["text"],
        f"notes={len(r['notes_alerts'])}/{len(r['notes_events'])} "
        f"handoff={len(r['handoff_alerts'])}/{len(r['handoff_events'])} "
        f"lens={[len(a['text']) for a in r['notes_alerts']]}/"
        f"{[len(e['text']) for e in r['notes_events']]}/"
        f"{[len(a['text']) for a in r['handoff_alerts']]}/"
        f"{[len(e['text']) for e in r['handoff_events']]}",
    ),
    lambda root, r: (
        len(r["before_alerts"]) == 1 and len(r["before_events"]) == 1
        and len(r["replayed"]) == 1
        and len(r["before_alerts"][0]["text"]) == bb.MAX_ALERT_TEXT
        and r["before_events"][0]["text"] == r["before_alerts"][0]["text"]
        and r["replayed"][0]["text"] == r["before_alerts"][0]["text"]
        and len(r["after_alerts"]) == 1 and len(r["after_events"]) == 1
        and r["after_events"][0]["text"] == r["after_alerts"][0]["text"]
        and r["drift"] is True,
        f"before={len(r['before_alerts'])}/{len(r['before_events'])} "
        f"replayed={len(r['replayed'])} after={len(r['after_alerts'])}/"
        f"{len(r['after_events'])} drift={r['drift']} "
        f"lens={[len(a['text']) for a in r['before_alerts']]}/"
        f"{[len(e['text']) for e in r['before_events']]}",
    ),
    lambda root, r: (
        _short_pair_ok(r["notes_alerts"], r["notes_events"],
                       "key 'shortkey' updated (note)")
        and _short_pair_ok(r["handoff_alerts"], r["handoff_events"],
                           "key 'shortkey' updated (note)"),
        f"notes={[(a['text']) for a in r['notes_alerts']]} "
        f"handoff={[(a['text']) for a in r['handoff_alerts']]} "
        f"counts={len(r['notes_alerts'])}/{len(r['notes_events'])}/"
        f"{len(r['handoff_alerts'])}/{len(r['handoff_events'])}",
    ),
    lambda root, r: (
        len(r["alerts"]) == 1 and len(r["events"]) == 1
        and len(r["pending"]) == 1
        and len(r["alerts"][0]["text"]) == 221
        and r["events"][0]["text"] == r["alerts"][0]["text"],
        f"alerts={len(r['alerts'])} events={len(r['events'])} "
        f"pending={len(r['pending'])} "
        f"lens={[len(a['text']) for a in r['alerts']]}/"
        f"{[len(e['text']) for e in r['events']]}",
    ),
    lambda root, r: (
        r["notes"].get("ok") is True and r["handoff"].get("ok") is True
        and len(r["notes_alerts"]) == 1 and len(r["notes_events"]) == 1
        and len(r["notes_alerts"][0]["text"]) == bb.MAX_ALERT_TEXT
        and r["notes_events"][0]["text"] == r["notes_alerts"][0]["text"]
        and len(r["handoff_alerts"]) == 1 and len(r["handoff_events"]) == 1
        and len(r["handoff_alerts"][0]["text"]) == bb.MAX_HANDOFF_TEXT
        and r["handoff_events"][0]["text"] == r["handoff_alerts"][0]["text"],
        f"notes={len(r['notes_alerts'])}/{len(r['notes_events'])} "
        f"handoff={len(r['handoff_alerts'])}/{len(r['handoff_events'])} "
        f"lens={[len(a['text']) for a in r['notes_alerts']]}/"
        f"{[len(e['text']) for e in r['notes_events']]}/"
        f"{[len(a['text']) for a in r['handoff_alerts']]}/"
        f"{[len(e['text']) for e in r['handoff_events']]}",
    ),
)

ACTIONS = (_a1, _a2, _a3, _a4, _a5, _a6, _a7, _a8)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    try:
        records = [_probe(name, action, check)
                   for name, action, check in zip(PROBE_NAMES, ACTIONS, CHECKS)]
    finally:
        bb._route_alerts = _PRODUCT_ROUTE
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"routed_alert_channel_budget_accuracy={passed / total:.2f} "
          f"({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
