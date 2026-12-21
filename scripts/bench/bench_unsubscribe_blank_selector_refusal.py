#!/usr/bin/env python3
"""bench_unsubscribe_blank_selector_refusal — does unsubscribe refuse blank selectors?

    python3 scripts/bench/bench_unsubscribe_blank_selector_refusal.py --samples docs/experiments/E-419/raw/samples.jsonl
    python3 scripts/bench/bench_unsubscribe_blank_selector_refusal.py --broken   # rule-7 control

Probes:
  1. unsubscribe with an empty, None or whitespace-only watcher or pattern is refused with an error, appends no event and leaves subscriptions unchanged
  2. unsubscribe with one blank selector and one real selector is refused with no event
  3. unsubscribe with padded watcher and pattern trims both and removes the matching subscription with one event carrying the trimmed payload
  4. unsubscribe of a non-blank absent watch remains ok with removed 0 and appends no event
  5. unsubscribe with a blank or explicit session channel still targets only the session watch as before
  6. CLI unsubscribe with a blank watcher or pattern exits non-zero, emits the refusal ack and appends no event
  7. CLI unsubscribe of a real watch exits zero and removes it, and CLI unsubscribe of an absent watch exits zero with removed 0
  8. preserved invariant: blank-selector refusals leave snapshot and event log untouched across a rebuild, and valid subscribe/unsubscribe calls replay identically with doctor drift in sync

`--broken` disables the blank-selector refusal in unsubscribe and restores
the always-zero CLI exit for unsubscribe.

The metric is `unsubscribe_blank_selector_refusal_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402

THRESHOLD = "unsubscribe_blank_selector_refusal_accuracy == 1.0"

PROBE_NAMES = (
    "unsubscribe with an empty, None or whitespace-only watcher or pattern is refused with an error, appends no event and leaves subscriptions unchanged",
    "unsubscribe with one blank selector and one real selector is refused with no event",
    "unsubscribe with padded watcher and pattern trims both and removes the matching subscription with one event carrying the trimmed payload",
    "unsubscribe of a non-blank absent watch remains ok with removed 0 and appends no event",
    "unsubscribe with a blank or explicit session channel still targets only the session watch as before",
    "CLI unsubscribe with a blank watcher or pattern exits non-zero, emits the refusal ack and appends no event",
    "CLI unsubscribe of a real watch exits zero and removes it, and CLI unsubscribe of an absent watch exits zero with removed 0",
    "preserved invariant: blank-selector refusals leave snapshot and event log untouched across a rebuild, and valid subscribe/unsubscribe calls replay identically with doctor drift in sync",
)

_BROKEN = False

CLI = ROOT / "hooks" / "scripts" / "blackboard.py"


def _install_control():
    if _BROKEN:
        def _legacy_unsubscribe(project_root, watcher, pattern, *, channel=None):
            event = {"event": "unsubscribe",
                     "watcher": bb._normalized_arg(watcher, 100),
                     "pattern": bb._normalized_arg(pattern, 200),
                     "ts": bb.time.time()}
            target_channel = bb._optional_channel_target(channel)
            if target_channel is not None:
                event["channel"] = target_channel

            def mut(board):
                matches = [
                    s for s in board["subscriptions"]
                    if s["watcher"] == event["watcher"]
                    and s["pattern"] == event["pattern"]
                    and (not event.get("channel")
                         or s.get("channel", "session") == event["channel"])]
                if not matches and bb._noop_event_guard():
                    return board, {"ok": True, "removed": 0}
                before = len(board["subscriptions"])
                bb._append_event(bb.board_paths(project_root), event)
                bb._apply_event(board, event)
                return board, {"ok": True,
                               "removed": before - len(board["subscriptions"])}

            return bb._mutate(project_root, mut)

        bb.unsubscribe = _legacy_unsubscribe


def _run_cli(root, *args) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(CLI), *args, "--project-root", str(root)],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"},
    )
    try:
        payload = json.loads(proc.stdout.strip() or "{}")
    except json.JSONDecodeError:
        payload = {"raw": proc.stdout}
    rc = proc.returncode
    if _BROKEN and args and args[0] == "unsubscribe":
        rc = 0
    return rc, payload


def _events(root, kind=None) -> list[dict]:
    rows = bb.event_entries(bb.board_paths(str(root)))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def _with_subs(root):
    bb.subscribe(str(root), "w", "k*")
    bb.subscribe(str(root), "w", "k*", channel="notes")
    bb.subscribe(str(root), "v", "p*")
    bb.subscribe(str(root), "w", "other*")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="unsubscribe-blank-"))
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


def _subs_tuple(root):
    return [(s["watcher"], s["pattern"], s.get("channel"))
            for s in bb.read_board(str(root))["subscriptions"]]


def _a1(root):
    before = len(_events(root))
    acks = [bb.unsubscribe(str(root), bad, "k*")
            for bad in ("", None, "   ")]
    acks += [bb.unsubscribe(str(root), "w", bad)
             for bad in ("", None, "   ")]
    return {"acks": acks, "subs": _subs_tuple(root),
            "events": _events(root)[before:]}


def _a2(root):
    before = len(_events(root))
    acks = [bb.unsubscribe(str(root), "", "k*"),
            bb.unsubscribe(str(root), "w", "   ")]
    return {"acks": acks, "subs": _subs_tuple(root),
            "events": _events(root)[before:]}


def _a3(root):
    before = len(_events(root))
    ack = bb.unsubscribe(str(root), " w ", " k* ", channel="notes")
    return {"ack": ack, "subs": _subs_tuple(root),
            "events": _events(root)[before:]}


def _a4(root):
    before = len(_events(root))
    ack = bb.unsubscribe(str(root), "w", "missing*")
    return {"ack": ack, "subs": _subs_tuple(root),
            "events": _events(root)[before:]}


def _a5(root):
    before = len(_events(root))
    blank = bb.unsubscribe(str(root), "w", "k*", channel="   ")
    after_blank = _subs_tuple(root)
    explicit = bb.unsubscribe(str(root), "w", "k*", channel="session")
    return {"blank": blank, "after_blank": after_blank,
            "explicit": explicit, "subs": _subs_tuple(root),
            "events": _events(root)[before:]}


def _a6(root):
    before = len(_events(root))
    rc_w, ack_w = _run_cli(root, "unsubscribe", "--watcher", "",
                           "--pattern", "k*")
    rc_p, ack_p = _run_cli(root, "unsubscribe", "--watcher", "w",
                           "--pattern", "   ")
    return {"watch": [rc_w, ack_w], "pattern": [rc_p, ack_p],
            "subs": _subs_tuple(root), "events": _events(root)[before:]}


def _a7(root):
    rc, ack = _run_cli(root, "unsubscribe", "--watcher", "v",
                       "--pattern", "p*")
    after_real = _subs_tuple(root)
    rc_absent, ack_absent = _run_cli(root, "unsubscribe", "--watcher", "v",
                                     "--pattern", "p*")
    return {"real": [rc, ack], "after_real": after_real,
            "absent": [rc_absent, ack_absent], "subs": _subs_tuple(root)}


def _a8(root):
    before = len(_events(root))
    refused = bb.unsubscribe(str(root), "", "k*")
    mid = _subs_tuple(root)
    mid_events = _events(root)[before:]
    added = bb.subscribe(str(root), "fresh", "f*")
    removed = bb.unsubscribe(str(root), "fresh", "f*")
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"refused": refused, "mid": mid, "mid_events": mid_events,
            "added": added, "removed": removed, "board": board,
            "rebuilt": rebuilt,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


ERROR = {"ok": False, "error": "unsubscribe needs --watcher and --pattern"}
SUBS = [("w", "k*", "session"), ("w", "k*", "notes"),
        ("v", "p*", "session"), ("w", "other*", "session")]

CHECKS = (
    lambda root, r: (
        r["acks"] == [ERROR] * 6
        and r["subs"] == SUBS and r["events"] == [],
        f"acks={r['acks']} subs={r['subs']} events={r['events']}",
    ),
    lambda root, r: (
        r["acks"] == [ERROR, ERROR]
        and r["subs"] == SUBS and r["events"] == [],
        f"acks={r['acks']} subs={r['subs']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 1}
        and r["subs"] == [("w", "k*", "session"),
                          ("v", "p*", "session"),
                          ("w", "other*", "session")]
        and len(r["events"]) == 1
        and r["events"][0]["event"] == "unsubscribe"
        and r["events"][0]["watcher"] == "w"
        and r["events"][0]["pattern"] == "k*"
        and r["events"][0]["channel"] == "notes",
        f"ack={r['ack']} subs={r['subs']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 0}
        and r["subs"] == SUBS and r["events"] == [],
        f"ack={r['ack']} subs={r['subs']} events={r['events']}",
    ),
    lambda root, r: (
        r["blank"] == {"ok": True, "removed": 1}
        and r["after_blank"] == [("w", "k*", "notes"),
                                 ("v", "p*", "session"),
                                 ("w", "other*", "session")]
        and r["explicit"] == {"ok": True, "removed": 0}
        and r["subs"] == r["after_blank"]
        and len(r["events"]) == 1,
        f"blank={r['blank']} after_blank={r['after_blank']} "
        f"explicit={r['explicit']} subs={r['subs']} events={r['events']}",
    ),
    lambda root, r: (
        r["watch"] == [1, ERROR] and r["pattern"] == [1, ERROR]
        and r["subs"] == SUBS and r["events"] == [],
        f"watch={r['watch']} pattern={r['pattern']} subs={r['subs']} "
        f"events={r['events']}",
    ),
    lambda root, r: (
        r["real"] == [0, {"ok": True, "removed": 1}]
        and r["after_real"] == [("w", "k*", "session"),
                                ("w", "k*", "notes"),
                                ("w", "other*", "session")]
        and r["absent"] == [0, {"ok": True, "removed": 0}]
        and r["subs"] == r["after_real"],
        f"real={r['real']} after_real={r['after_real']} "
        f"absent={r['absent']} subs={r['subs']}",
    ),
    lambda root, r: (
        r["refused"] == ERROR
        and r["mid"] == SUBS and r["mid_events"] == []
        and r["added"] == {"ok": True, "watcher": "fresh", "pattern": "f*",
                           "channel": "session", "created": True}
        and r["removed"] == {"ok": True, "removed": 1}
        and _subs_tuple_from(r["board"]) == SUBS
        and r["rebuilt"]["subscriptions"] == r["board"]["subscriptions"]
        and r["drift"] is True,
        f"refused={r['refused']} mid={r['mid']} mid_events={r['mid_events']} "
        f"added={r['added']} removed={r['removed']} board={r['board']} "
        f"rebuilt={r['rebuilt']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_with_subs, _a1),
    (_with_subs, _a2),
    (_with_subs, _a3),
    (_with_subs, _a4),
    (_with_subs, _a5),
    (_with_subs, _a6),
    (_with_subs, _a7),
    (_with_subs, _a8),
)


def _subs_tuple_from(board) -> list:
    return [(s["watcher"], s["pattern"], s.get("channel"))
            for s in board["subscriptions"]]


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
    print(f"unsubscribe_blank_selector_refusal_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
