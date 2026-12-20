#!/usr/bin/env python3
"""bench_unsubscribe_channel_normalization — does unsubscribe normalize a provided channel like subscribe?

    python3 scripts/bench/bench_unsubscribe_channel_normalization.py --samples docs/experiments/E-402/raw/samples.jsonl
    python3 scripts/bench/bench_unsubscribe_channel_normalization.py --broken   # rule-7 control

Probes:
  1. unsubscribing a watch pair with a whitespace-padded channel removes only the trimmed channel's watch and leaves the other channels live
  2. unsubscribing with a whitespace-only channel removes only the session watch and leaves the notes watch live
  3. unsubscribing with an empty string removes only the session watch and leaves the notes watch live
  4. omitting the channel still removes every channel for the pair in one call with one event
  5. the unsubscribe event stores the normalized session channel for a whitespace-only selector and replay after snapshot loss keeps the remaining subscriptions and doctor drift in sync
  6. unsubscribing with a whitespace-only channel when only a notes watch exists is a no-op with removed 0, no new event and leaves the notes watch live
  7. preserved invariant: exact-channel unsubscribe still removes only that channel, leaves the others live and stops routing on the removed channel while the remaining channel still receives alerts
  8. preserved invariant: blank-channel normalization keeps the channel cap and a padded channel subscription can be removed by a padded spelling and survives snapshot replay with doctor drift in sync

`--broken` restores the pre-fix raw truthiness and raw event channel so blank
or padded channel spellings remove every channel instead of their normalized
target.

The metric is `unsubscribe_channel_normalization_accuracy`.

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

THRESHOLD = "unsubscribe_channel_normalization_accuracy == 1.0"

PROBE_NAMES = (
    "unsubscribing a watch pair with a whitespace-padded channel removes only the trimmed channel's watch and leaves the other channels live",
    "unsubscribing with a whitespace-only channel removes only the session watch and leaves the notes watch live",
    "unsubscribing with an empty string removes only the session watch and leaves the notes watch live",
    "omitting the channel still removes every channel for the pair in one call with one event",
    "the unsubscribe event stores the normalized trimmed channel and replay after snapshot loss keeps the remaining subscriptions and doctor drift in sync",
    "unsubscribing a padded channel that has no watch is a no-op with removed 0 and no new event",
    "preserved invariant: exact-channel unsubscribe still removes only that channel, leaves the others live and stops routing on the removed channel while the remaining channel still receives alerts",
    "preserved invariant: blank-channel normalization keeps the channel cap and a padded channel subscription can be removed by a padded spelling and survives snapshot replay with doctor drift in sync",
)

_BROKEN = False


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _install_control():
    if _BROKEN:
        bb._optional_channel_target = (
            lambda channel: str(channel).strip()[:bb.MAX_CHANNEL_LEN]
            if channel else None)


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="unsubscribe-channel-"))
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


def _channels(root):
    return sorted(s["channel"] for s in bb.read_board(str(root))["subscriptions"])


def _multi(root):
    for ch in ("session", "notes", "stop"):
        bb.subscribe(str(root), "w", "k*", channel=ch)


def _session_notes(root):
    for ch in ("session", "notes"):
        bb.subscribe(str(root), "w", "k*", channel=ch)


def _a1(root):
    mark = len(_entries(root))
    ack = bb.unsubscribe(str(root), "w", "k*", channel="  notes  ")
    new = _entries(root)[mark:]
    return {"ack": ack, "new": new, "channels": _channels(root)}


def _a2(root):
    mark = len(_entries(root))
    ack = bb.unsubscribe(str(root), "w", "k*", channel="   ")
    new = _entries(root)[mark:]
    return {"ack": ack, "new": new, "channels": _channels(root)}


def _a3(root):
    mark = len(_entries(root))
    ack = bb.unsubscribe(str(root), "w", "k*", channel="")
    new = _entries(root)[mark:]
    return {"ack": ack, "new": new, "channels": _channels(root)}


def _a4(root):
    mark = len(_entries(root))
    ack = bb.unsubscribe(str(root), "w", "k*")
    new = _entries(root)[mark:]
    return {"ack": ack, "new": new, "channels": _channels(root)}


def _a5(root):
    mark = len(_entries(root))
    ack = bb.unsubscribe(str(root), "w", "k*", channel="   ")
    new = _entries(root)[mark:]
    before = _channels(root)
    bb.rebuild(str(root))
    return {"ack": ack, "new": new, "before": before,
            "after": _channels(root),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a6(root):
    mark = len(_entries(root))
    ack = bb.unsubscribe(str(root), "w", "k*", channel="   ")
    new = _entries(root)[mark:]
    return {"ack": ack, "new": new, "channels": _channels(root)}


def _a7(root):
    ack = bb.unsubscribe(str(root), "w", "k*", channel="none")
    bb.write_key(str(root), "k1", "v")
    alerts_none = bb.pending_alerts(str(root), "none")
    alerts_session = bb.pending_alerts(str(root), "session")
    return {"ack": ack, "channels": _channels(root),
            "alerts_none": alerts_none, "alerts_session": alerts_session}


def _a8(root):
    long_channel = " c" + "x" * (bb.MAX_CHANNEL_LEN + 10) + " "
    bb.subscribe(str(root), "w", "k*", channel=long_channel)
    bb.subscribe(str(root), "w2", "k*", channel="  padded  ")
    capped = sorted(s["channel"] for s in bb.read_board(str(root))["subscriptions"])
    removed_long = bb.unsubscribe(str(root), "w", "k*", channel=long_channel)
    removed_padded = bb.unsubscribe(str(root), "w2", "k*", channel=" padded ")
    before = _channels(root)
    bb.rebuild(str(root))
    return {"capped": capped, "removed_long": removed_long,
            "removed_padded": removed_padded,
            "before": before, "after": _channels(root),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 1}
        and len(r["new"]) == 1
        and r["new"][0].get("event") == "unsubscribe"
        and r["new"][0].get("channel") == "notes"
        and r["channels"] == ["session", "stop"],
        f"ack={r['ack']} new={r['new']} channels={r['channels']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 1}
        and len(r["new"]) == 1
        and r["new"][0].get("channel") == "session"
        and r["channels"] == ["notes"],
        f"ack={r['ack']} new={r['new']} channels={r['channels']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 1}
        and len(r["new"]) == 1
        and r["new"][0].get("channel") == "session"
        and r["channels"] == ["notes"],
        f"ack={r['ack']} new={r['new']} channels={r['channels']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 3}
        and len(r["new"]) == 1
        and "channel" not in r["new"][0]
        and r["channels"] == [],
        f"ack={r['ack']} new={r['new']} channels={r['channels']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 1}
        and len(r["new"]) == 1
        and r["new"][0].get("channel") == "session"
        and r["before"] == ["notes", "stop"]
        and r["after"] == r["before"] and r["drift"] is True,
        f"ack={r['ack']} new={r['new']} before={r['before']} after={r['after']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 0}
        and r["new"] == []
        and r["channels"] == ["notes"],
        f"ack={r['ack']} new={r['new']} channels={r['channels']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 1}
        and r["channels"] == ["session"]
        and r["alerts_none"] == []
        and len(r["alerts_session"]) == 1,
        f"ack={r['ack']} channels={r['channels']} alerts_none={r['alerts_none']} alerts_session={r['alerts_session']}",
    ),
    lambda root, r: (
        len(r["capped"]) == 2
        and r["removed_long"] == {"ok": True, "removed": 1}
        and r["removed_padded"] == {"ok": True, "removed": 1}
        and r["before"] == [] and r["after"] == []
        and r["drift"] is True,
        f"capped={r['capped']} removed_long={r['removed_long']} removed_padded={r['removed_padded']} before={r['before']} after={r['after']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_multi, _a1),
    (_session_notes, _a2),
    (_session_notes, _a3),
    (_multi, _a4),
    (_multi, _a5),
    (lambda root: bb.subscribe(str(root), "w", "k*", channel="notes"), _a6),
    (lambda root: [bb.subscribe(str(root), "w", "k*", channel=ch)
                   for ch in ("session", "none")], _a7),
    (lambda root: None, _a8),
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    records = []
    for name, (setup, action), check in zip(PROBE_NAMES, ACTIONS, CHECKS):
        records.append(_probe(name, setup, action, check))
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"unsubscribe_channel_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
