#!/usr/bin/env python3
"""bench_handoff_replace_event_cap — does replace_handoff cap its edit event?

    python3 scripts/bench/bench_handoff_replace_event_cap.py --samples docs/experiments/E-422/raw/samples.jsonl
    python3 scripts/bench/bench_handoff_replace_event_cap.py --broken   # rule-7 control

Probes:
  1. replacing a waiting hand-off with an overlong note appends an alert-edit event whose text equals the capped budget and matches the folded alert text
  2. replay of that replacement keeps the original alert id and ts while the text is the capped note
  3. replacing with a note at or below the budget stores the text unchanged in both event and alert
  4. repeating the same overlong replacement is a no-op that appends no event
  5. replacing with a different overlong note appends exactly one edit event carrying the capped payload
  6. preserved invariant: replacing a retired signal is refused with no event and no text change
  7. preserved invariant: replacing with no waiting signal falls back to post_alert, which caps the new alert event text
  8. preserved invariant: snapshot rebuild matches the live board and doctor drift stays in sync

`--broken` disables the capped edit payload, restoring the pre-fix
replace_handoff that appended the raw new_text into the event log.

The metric is `handoff_replace_event_cap_accuracy`.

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
from modules import blackboard_handoff as ho  # noqa: E402

THRESHOLD = "handoff_replace_event_cap_accuracy == 1.0"

PROBE_NAMES = (
    "replacing a waiting hand-off with an overlong note appends an alert-edit event whose text equals the capped budget and matches the folded alert text",
    "replay of that replacement keeps the original alert id and ts while the text is the capped note",
    "replacing with a note at or below the budget stores the text unchanged in both event and alert",
    "repeating the same overlong replacement is a no-op that appends no event",
    "replacing with a different overlong note appends exactly one edit event carrying the capped payload",
    "preserved invariant: replacing a retired signal is refused with no event and no text change",
    "preserved invariant: replacing with no waiting signal falls back to post_alert, which caps the new alert event text",
    "preserved invariant: snapshot rebuild matches the live board and doctor drift stays in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        ho._bounded_handoff_text = lambda text, cap: text


def _events(root, kind=None) -> list[dict]:
    rows = bb.event_entries(bb.board_paths(str(root)))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def _with_handoff(root):
    bb.post_handoff(str(root), "dev", "story.1-1", "old note")


def _with_retired_handoff(root):
    bb.post_handoff(str(root), "dev", "story.1-1", "old note")
    marker = bb.read_board(str(root))["alerts"][0]["id"]
    bb.retire(str(root), marker, reason="withdrawn")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="handoff-edit-cap-"))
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


def _long_note(prefix="long"):
    return prefix + "x" * (bb.MAX_HANDOFF_TEXT + 200)


def _a1(root):
    before = len(_events(root))
    before_alert = bb.read_board(str(root))["alerts"][0]
    note = _long_note()
    ack = bb.replace_handoff(str(root), "dev", "story.1-1", note)
    alert = bb.read_board(str(root))["alerts"][0]
    new_events = _events(root)[before:]
    edits = [e for e in new_events if e.get("event") == "alert-edit"]
    return {"ack": ack, "alert": alert, "edits": edits,
            "old": before_alert, "note": note}


def _a2(root):
    old = bb.read_board(str(root))["alerts"][0]
    note = _long_note()
    bb.replace_handoff(str(root), "dev", "story.1-1", note)
    before = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"old": old, "before": before, "rebuilt": rebuilt,
            "expected": f"story.1-1: {note}"[:bb.MAX_HANDOFF_TEXT]}


def _a3(root):
    exact = "e" * (bb.MAX_HANDOFF_TEXT - len("story.1-1: "))
    short = "short note"
    before = len(_events(root))
    first = bb.replace_handoff(str(root), "dev", "story.1-1", exact)
    first_alert = bb.read_board(str(root))["alerts"][0]
    first_edit = [e for e in _events(root)[before:]
                  if e.get("event") == "alert-edit"]
    second = bb.replace_handoff(str(root), "dev", "story.1-1", short)
    second_alert = bb.read_board(str(root))["alerts"][0]
    second_edit = [e for e in _events(root)[before:]
                   if e.get("event") == "alert-edit"][len(first_edit):]
    return {"exact": exact, "short": short, "first": first,
            "first_alert": first_alert, "first_edit": first_edit,
            "second": second, "second_alert": second_alert,
            "second_edit": second_edit}


def _a4(root):
    note = _long_note()
    first = bb.replace_handoff(str(root), "dev", "story.1-1", note)
    before = len(_events(root))
    again = bb.replace_handoff(str(root), "dev", "story.1-1", note)
    return {"first": first, "again": again,
            "events": _events(root)[before:]}


def _a5(root):
    bb.replace_handoff(str(root), "dev", "story.1-1", _long_note("one"))
    before = len(_events(root))
    other = _long_note("two")
    ack = bb.replace_handoff(str(root), "dev", "story.1-1", other)
    alert = bb.read_board(str(root))["alerts"][0]
    new_events = _events(root)[before:]
    edits = [e for e in new_events if e.get("event") == "alert-edit"]
    return {"ack": ack, "alert": alert, "edits": edits, "other": other}


def _a6(root):
    before_alert = bb.read_board(str(root))["alerts"][0]
    before = len(_events(root))
    ack = bb.replace_handoff(str(root), "dev", "story.1-1",
                             _long_note())
    return {"ack": ack, "alert": bb.read_board(str(root))["alerts"][0],
            "old": before_alert, "events": _events(root)[before:]}


def _a7(root):
    before = len(_events(root))
    note = _long_note("fresh")
    ack = bb.replace_handoff(str(root), "qa", "story.1-2", note)
    alert = [a for a in bb.read_board(str(root))["alerts"]
             if a.get("channel") == "handoff.qa"][0]
    new_events = _events(root)[before:]
    edits = [e for e in new_events if e.get("event") == "alert-edit"]
    alerts = [e for e in new_events if e.get("event") == "alert"]
    return {"ack": ack, "alert": alert, "edits": edits, "alerts": alerts,
            "note": note}


def _a8(root):
    bb.replace_handoff(str(root), "dev", "story.1-1", _long_note("one"))
    bb.replace_handoff(str(root), "dev", "story.1-1", _long_note("two"))
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"board": board, "rebuilt": rebuilt,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _expected(note: str) -> str:
    return f"story.1-1: {note}"[:bb.MAX_HANDOFF_TEXT]


CHECKS = (
    lambda root, r: (
        r["ack"].get("ok") is True and len(r["edits"]) == 1
        and r["edits"][0]["text"] == _expected(r["note"])
        and len(r["edits"][0]["text"]) == bb.MAX_HANDOFF_TEXT
        and r["alert"]["text"] == r["edits"][0]["text"]
        and r["alert"]["id"] == r["old"]["id"]
        and r["alert"]["ts"] == r["old"]["ts"],
        f"ack={r['ack']} alert={r['alert']} edits={r['edits']} "
        f"old={r['old']}",
    ),
    lambda root, r: (
        r["before"]["alerts"] == r["rebuilt"]["alerts"]
        and r["before"]["alerts"][0]["id"] == r["old"]["id"]
        and r["before"]["alerts"][0]["ts"] == r["old"]["ts"]
        and r["rebuilt"]["alerts"][0]["text"] == r["expected"]
        and len(r["rebuilt"]["alerts"][0]["text"]) == bb.MAX_HANDOFF_TEXT,
        f"old={r['old']} before={r['before']} rebuilt={r['rebuilt']} "
        f"expected={r['expected']}",
    ),
    lambda root, r: (
        r["first"].get("ok") is True and r["second"].get("ok") is True
        and r["first_edit"][0]["text"] == f"story.1-1: {r['exact']}"
        and r["first_alert"]["text"] == r["first_edit"][0]["text"]
        and r["second_edit"][0]["text"] == f"story.1-1: {r['short']}"
        and r["second_alert"]["text"] == r["second_edit"][0]["text"],
        f"exact={r['exact']} short={r['short']} first={r['first']} "
        f"first_alert={r['first_alert']} first_edit={r['first_edit']} "
        f"second={r['second']} second_alert={r['second_alert']} "
        f"second_edit={r['second_edit']}",
    ),
    lambda root, r: (
        r["first"].get("ok") is True
        and r["again"] == {"ok": True, "replaced": False, "count": 0,
                           "duplicate": True, "channel": "handoff.dev",
                           "root": r["again"].get("root")}
        and r["events"] == [],
        f"first={r['first']} again={r['again']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True and len(r["edits"]) == 1
        and r["edits"][0]["text"] == _expected(r["other"])
        and len(r["edits"][0]["text"]) == bb.MAX_HANDOFF_TEXT
        and r["alert"]["text"] == r["edits"][0]["text"],
        f"ack={r['ack']} alert={r['alert']} edits={r['edits']} "
        f"other={r['other']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is False and r["ack"].get("retired") is True
        and r["alert"] == r["old"] and r["events"] == [],
        f"ack={r['ack']} alert={r['alert']} old={r['old']} "
        f"events={r['events']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True and r["ack"].get("replaced") is False
        and r["edits"] == [] and len(r["alerts"]) == 1
        and r["alerts"][0]["text"] == _expected(r["note"]).replace(
            "story.1-1", "story.1-2", 1)
        and len(r["alerts"][0]["text"]) == bb.MAX_HANDOFF_TEXT
        and r["alert"]["text"] == r["alerts"][0]["text"],
        f"ack={r['ack']} alert={r['alert']} edits={r['edits']} "
        f"alerts={r['alerts']} note={r['note']}",
    ),
    lambda root, r: (
        r["rebuilt"]["alerts"] == r["board"]["alerts"]
        and r["rebuilt"]["canvases"] == r["board"]["canvases"]
        and r["drift"] is True,
        f"board={r['board']} rebuilt={r['rebuilt']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_with_handoff, _a1),
    (_with_handoff, _a2),
    (_with_handoff, _a3),
    (_with_handoff, _a4),
    (_with_handoff, _a5),
    (_with_retired_handoff, _a6),
    (lambda root: None, _a7),
    (_with_handoff, _a8),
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
    print(f"handoff_replace_event_cap_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
