#!/usr/bin/env python3
"""bench_alert_channel_normalization — do pending and consumed alert channels normalize like stored channels?

    python3 scripts/bench/bench_alert_channel_normalization.py --samples docs/experiments/E-398/raw/samples.jsonl
    python3 scripts/bench/bench_alert_channel_normalization.py --broken   # rule-7 control

Probes:
  1. pending_alerts with a whitespace-padded channel finds the alert stored on the trimmed channel
  2. pending_alerts with a whitespace-only channel returns every live alert like the omitted and empty filters
  3. pending_alerts with an empty string returns every live alert and still hides retired alerts
  4. consume_alerts with a whitespace-padded channel consumes and returns only that channel's live alerts, leaves the other channel untouched and appends one consume event with the trimmed channel
  5. consume_alerts with a whitespace-only channel consumes the session channel like post_alert's blank-channel fallback, leaves other channels untouched and records a session consume event
  6. consuming a waiting handoff through a padded handoff channel completes the handshake, folds the consumed tally on padded spelling, survives snapshot loss via replay with doctor drift in sync
  7. preserved invariant: consuming a padded channel with only retired alerts still clears the channel and drops freshness metadata but delivers nothing, and consuming an empty channel appends no event
  8. preserved invariant: pending_alerts with None returns all live alerts, exact-channel consume still works, and a normal consume replay keeps event entries and doctor drift in sync

`--broken` restores the pre-fix raw-channel comparisons so padded channels
match nothing and whitespace-only channels filter against an impossible name.

The metric is `alert_channel_normalization_accuracy`.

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

THRESHOLD = "alert_channel_normalization_accuracy == 1.0"

PROBE_NAMES = (
    "pending_alerts with a whitespace-padded channel finds the alert stored on the trimmed channel",
    "pending_alerts with a whitespace-only channel returns every live alert like the omitted and empty filters",
    "pending_alerts with an empty string returns every live alert and still hides retired alerts",
    "consume_alerts with a whitespace-padded channel consumes and returns only that channel's live alerts, leaves the other channel untouched and appends one consume event with the trimmed channel",
    "consume_alerts with a whitespace-only channel consumes the session channel like post_alert's blank-channel fallback, leaves other channels untouched and records a session consume event",
    "consuming a waiting handoff through a padded handoff channel completes the handshake, folds the consumed tally on padded spelling, survives snapshot loss via replay with doctor drift in sync",
    "preserved invariant: consuming a padded channel with only retired alerts still clears the channel and drops freshness metadata but delivers nothing, and consuming an empty channel appends no event",
    "preserved invariant: pending_alerts with None returns all live alerts, exact-channel consume still works, and a normal consume replay keeps event entries and doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        bb._normalized_channel = lambda value: value
        bb._optional_channel_filter = lambda value: value


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="alert-channel-normalization-"))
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


def _two_channels(root):
    bb.post_alert(str(root), "notes", "info", "n1")
    bb.post_alert(str(root), "session", "info", "s1")


def _two_channels_retired(root):
    bb.post_alert(str(root), "notes", "info", "n1")
    bb.post_alert(str(root), "notes", "info", "withdrawn-claim")
    retired = [a for a in bb.read_board(str(root))["alerts"]
               if a["text"] == "withdrawn-claim"][0]
    bb.retire(str(root), retired["id"], reason="done")


def _padded_handoff(root):
    bb.post_handoff(str(root), "ux", "story.1", "done")


def _retired_only_channel(root):
    bb.post_alert(str(root), "notes", "info", "withdrawn-claim")
    retired = bb.read_board(str(root))["alerts"][0]
    bb.retire(str(root), retired["id"], reason="done")


def _a1(root):
    return {"padded": bb.pending_alerts(str(root), " notes "),
            "exact": bb.pending_alerts(str(root), "notes")}


def _a2(root):
    return {"ws": bb.pending_alerts(str(root), "   "),
            "omitted": bb.pending_alerts(str(root)),
            "empty": bb.pending_alerts(str(root), "")}


def _a3(root):
    ws = bb.pending_alerts(str(root), "")
    all_ = bb.pending_alerts(str(root))
    return {"empty": ws, "all": all_}


def _a4(root):
    mark = len(_entries(root))
    taken = bb.consume_alerts(str(root), " notes ")
    new = _entries(root)[mark:]
    return {"taken": taken, "new": new,
            "remaining": bb.pending_alerts(str(root), None)}


def _a5(root):
    mark = len(_entries(root))
    taken = bb.consume_alerts(str(root), "   ")
    new = _entries(root)[mark:]
    return {"taken": taken, "new": new,
            "remaining": bb.pending_alerts(str(root), None)}


def _a6(root):
    taken = bb.consume_alerts(str(root), " handoff.ux ")
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"taken": taken, "consumed": board.get("consumed"),
            "rebuilt_consumed": rebuilt.get("consumed"),
            "rebuilt_alerts": rebuilt.get("alerts"),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a7(root):
    mark = len(_entries(root))
    taken = bb.consume_alerts(str(root), " notes ")
    new = _entries(root)[mark:]
    board = bb.read_board(str(root))
    mid = len(_entries(root))
    empty = bb.consume_alerts(str(root), "ghost")
    return {"taken": taken, "new": new, "alerts": board.get("alerts"),
            "empty": empty, "ghost_delta": len(_entries(root)) - mid}


def _a8(root):
    all_ = bb.pending_alerts(str(root))
    taken = bb.consume_alerts(str(root), "notes")
    board = bb.read_board(str(root))
    entries = [e for e in _entries(root) if e.get("event") == "consume"]
    bb.rebuild(str(root))
    return {"all": all_, "taken": taken,
            "remaining": bb.pending_alerts(str(root), None),
            "entries": entries,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        [a["text"] for a in r["padded"]] == ["n1"]
        and r["padded"] == r["exact"],
        f"padded={[a['text'] for a in r['padded']]} exact={[a['text'] for a in r['exact']]}",
    ),
    lambda root, r: (
        sorted(a["text"] for a in r["ws"]) == ["n1", "s1"]
        and r["ws"] == r["omitted"] == r["empty"],
        f"ws={[a['text'] for a in r['ws']]} omitted={[a['text'] for a in r['omitted']]} empty={[a['text'] for a in r['empty']]}",
    ),
    lambda root, r: (
        "n1" in [a["text"] for a in r["empty"]]
        and "withdrawn-claim" not in [a["text"] for a in r["empty"]]
        and r["empty"] == r["all"] and len(r["empty"]) == 2,
        f"empty={[a['text'] for a in r['empty']]} all={[a['text'] for a in r['all']]}",
    ),
    lambda root, r: (
        [a["text"] for a in r["taken"]] == ["n1"]
        and len(r["new"]) == 1 and r["new"][0].get("event") == "consume"
        and r["new"][0].get("channel") == "notes"
        and [a["text"] for a in r["remaining"]] == ["s1"],
        f"taken={[a['text'] for a in r['taken']]} new={r['new']} remaining={[a['text'] for a in r['remaining']]}",
    ),
    lambda root, r: (
        [a["text"] for a in r["taken"]] == ["s1"]
        and len(r["new"]) == 1 and r["new"][0].get("event") == "consume"
        and r["new"][0].get("channel") == "session"
        and [a["text"] for a in r["remaining"]] == ["n1"],
        f"taken={[a['text'] for a in r['taken']]} new={r['new']} remaining={[a['text'] for a in r['remaining']]}",
    ),
    lambda root, r: (
        len(r["taken"]) == 1 and r["taken"][0]["channel"] == "handoff.ux"
        and sum(v for d in (r["consumed"] or {}).values()
                for v in d.values()) == 1
        and r["rebuilt_consumed"] == r["consumed"]
        and r["rebuilt_alerts"] == [] and r["drift"] is True,
        f"taken={[(a['channel'], a['text']) for a in r['taken']]} consumed={r['consumed']} rebuilt_consumed={r['rebuilt_consumed']} rebuilt_alerts={r['rebuilt_alerts']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["taken"] == []
        and [a for a in r["alerts"] if a.get("channel") == "notes"] == []
        and len(r["new"]) == 1 and r["new"][0].get("channel") == "notes"
        and r["empty"] == [] and r["ghost_delta"] == 0,
        f"taken={r['taken']} alerts={r['alerts']} new={r['new']} empty={r['empty']} ghost_delta={r['ghost_delta']}",
    ),
    lambda root, r: (
        sorted(a["text"] for a in r["all"]) == ["n1", "s1"]
        and [a["text"] for a in r["taken"]] == ["n1"]
        and [a["text"] for a in r["remaining"]] == ["s1"]
        and len(r["entries"]) == 1 and r["entries"][0].get("channel") == "notes"
        and r["drift"] is True,
        f"all={[a['text'] for a in r['all']]} taken={[a['text'] for a in r['taken']]} remaining={[a['text'] for a in r['remaining']]} entries={r['entries']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_two_channels, _a1),
    (_two_channels, _a2),
    (_two_channels_retired, _a3),
    (_two_channels, _a4),
    (_two_channels, _a5),
    (_padded_handoff, _a6),
    (_retired_only_channel, _a7),
    (_two_channels, _a8),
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
    print(f"alert_channel_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
