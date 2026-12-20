#!/usr/bin/env python3
"""bench_handoff_replace_noop — is replacing a handoff with the same note a no-op?

    python3 scripts/bench/bench_handoff_replace_noop.py --samples docs/experiments/E-385/raw/samples.jsonl
    python3 scripts/bench/bench_handoff_replace_noop.py --broken   # rule-7 control

Probes:
  1. replacing a waiting handoff with the identical note appends no event and keeps the alert id, ts and text
  2. replacing again with the identical note returns ok true with duplicate true and count zero
  3. replay from the event log after identical replacements preserves the signal, text, ts and event count while doctor drift stays in sync
  4. a mixed channel with one identical and one differing waiting signal appends exactly one alert-edit and reports count one
  5. a same-text replacement carrying a different valid sender appends one alert-edit and updates the stored sender
  6. replacing with a changed note appends one alert-edit, keeps the original ts and updates pending_handoffs text
  7. preserved invariant: retired signals are still refused without an edit event, and a consumed handshake is not resurrected while an empty channel still posts fresh
  8. preserved invariant: first post plus different-note replacement survives snapshot loss via event-log replay with exactly one waiting signal

`--broken` disables the no-op event guard so identical replacements append
alert-edit events, as the pre-fix path did.

The metric is `handoff_replace_noop_accuracy`.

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

THRESHOLD = "handoff_replace_noop_accuracy == 1.0"

PROBE_NAMES = (
    "replacing a waiting handoff with the identical note appends no event and keeps the alert id, ts and text",
    "replacing again with the identical note returns ok true with duplicate true and count zero",
    "replay from the event log after identical replacements preserves the signal, text, ts and event count while doctor drift stays in sync",
    "a mixed channel with one identical and one differing waiting signal appends exactly one alert-edit and reports count one",
    "a same-text replacement carrying a different valid sender appends one alert-edit and updates the stored sender",
    "replacing with a changed note appends one alert-edit, keeps the original ts and updates pending_handoffs text",
    "preserved invariant: retired signals are still refused without an edit event, and a consumed handshake is not resurrected while an empty channel still posts fresh",
    "preserved invariant: first post plus different-note replacement survives snapshot loss via event-log replay with exactly one waiting signal",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="handoff-replace-noop-"))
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


def _with_waiting(root):
    bb.write_key(str(root), "prd.acme", "x")
    bb.post_handoff(str(root), "ux", "prd.acme", "note")


def _with_mixed(root):
    bb.write_key(str(root), "prd.acme", "x")
    bb.post_handoff(str(root), "ux", "prd.acme", "one")
    bb.post_handoff(str(root), "ux", "prd.acme", "two")


def _alert(root):
    alerts = [a for a in bb.read_board(str(root))["alerts"]
              if a.get("channel") == "handoff.ux"]
    return alerts[0] if alerts else {}


def _identical_once(root):
    before = dict(_alert(root))
    mark = _events(root)
    ack = bb.replace_handoff(str(root), "ux", "prd.acme", "note")
    return {"before": before, "after": dict(_alert(root)),
            "delta": _events(root) - mark, "ack": ack}


def _identical_twice(root):
    bb.replace_handoff(str(root), "ux", "prd.acme", "note")
    mark = _events(root)
    ack = bb.replace_handoff(str(root), "ux", "prd.acme", "note")
    return {"delta": _events(root) - mark, "ack": ack}


def _identical_then_rebuild(root):
    before = dict(_alert(root))
    mark = _events(root)
    bb.replace_handoff(str(root), "ux", "prd.acme", "note")
    bb.replace_handoff(str(root), "ux", "prd.acme", "note")
    events_after = _events(root)
    bb.rebuild(str(root))
    after = dict(_alert(root))
    return {"before": before, "after": after, "delta": events_after - mark,
            "post_rebuild_events": _events(root),
            "pending": len(bb.pending_handoffs(str(root), "ux")),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _mixed_replace(root):
    before = [a["text"] for a in bb.read_board(str(root))["alerts"]
              if a.get("channel") == "handoff.ux"]
    mark = _events(root)
    ack = bb.replace_handoff(str(root), "ux", "prd.acme", "two")
    after = [a["text"] for a in bb.read_board(str(root))["alerts"]
             if a.get("channel") == "handoff.ux"]
    return {"before": before, "after": after, "delta": _events(root) - mark,
            "ack": ack}


def _sender_change(root):
    before = dict(_alert(root))
    mark = _events(root)
    first = bb.replace_handoff(str(root), "ux", "prd.acme", "note",
                               sender="create-prd")
    first_delta = _events(root) - mark
    after = dict(_alert(root))
    mark = _events(root)
    again = bb.replace_handoff(str(root), "ux", "prd.acme", "note",
                               sender="create-prd")
    return {"before": before, "after": after, "delta": first_delta,
            "ack": first, "repeat_delta": _events(root) - mark,
            "repeat_ack": again}


def _changed_note(root):
    before = dict(_alert(root))
    mark = _events(root)
    ack = bb.replace_handoff(str(root), "ux", "prd.acme", "corrected")
    waiting = bb.pending_handoffs(str(root), "ux")
    return {"before": before, "after": dict(_alert(root)),
            "waiting": [w["text"] for w in waiting],
            "delta": _events(root) - mark, "ack": ack}


def _retired_and_consumed(root):
    bb.write_key(str(root), "other.run", "x")
    bb.post_handoff(str(root), "spec", "other.run", "x")
    bb.consume_alerts(str(root), "handoff.spec")
    bb.post_handoff(str(root), "retired-chan", "other.run", "draft")
    aid = [a for a in bb.read_board(str(root))["alerts"]
           if a.get("channel") == "handoff.retired-chan"][0]["id"]
    bb.retire(str(root), aid, reason="withdrawn")
    mark = _events(str(root))
    refused = bb.replace_handoff(str(root), "retired-chan", "other.run",
                                 "corrected")
    refused_delta = _events(str(root)) - mark
    fresh = bb.replace_handoff(str(root), "fresh-chan", "other.run", "hello")
    return {"refused": refused, "refused_delta": refused_delta,
            "fresh": fresh,
            "fresh_waiting": [w["text"] for w in
                              bb.pending_handoffs(str(root), "fresh-chan")],
            "spec_waiting": [w["text"] for w in
                             bb.pending_handoffs(str(root), "spec")]}


def _survives_snapshot_loss(root):
    bb.replace_handoff(str(root), "ux", "prd.acme", "fixed note")
    snap = pathlib.Path(bb.board_paths(str(root))["snapshot"])
    if snap.exists():
        snap.unlink()
    waiting = bb.pending_handoffs(str(root), "ux")
    return {"waiting": [w["text"] for w in waiting],
            "count": len(waiting),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _with_waiting, _identical_once,
               lambda r, res: (res["delta"] == 0
                               and res["after"].get("id") == res["before"].get("id")
                               and res["after"].get("ts") == res["before"].get("ts")
                               and res["after"].get("text") == res["before"].get("text"),
                               f"delta={res['delta']} total_events={_events(r)}")),
        _probe(PROBE_NAMES[1], _with_waiting, _identical_twice,
               lambda r, res: (res["delta"] == 0
                               and res["ack"].get("ok") is True
                               and res["ack"].get("duplicate") is True
                               and res["ack"].get("count") == 0,
                               f"delta={res['delta']} ack={res['ack']}")),
        _probe(PROBE_NAMES[2], _with_waiting, _identical_then_rebuild,
               lambda r, res: (res["delta"] == 0
                               and res["after"].get("text") == res["before"].get("text")
                               and res["after"].get("ts") == res["before"].get("ts")
                               and res["post_rebuild_events"] == _events(r)
                               and res["pending"] == 1
                               and res["drift"] is True,
                               f"delta={res['delta']} drift={res['drift']!r} pending={res['pending']}")),
        _probe(PROBE_NAMES[3], _with_mixed, _mixed_replace,
               lambda r, res: (res["delta"] == 1
                               and res["ack"].get("count") == 1
                               and res["ack"].get("replaced") is True
                               and res["before"] == ["prd.acme: one", "prd.acme: two"]
                               and res["after"] == ["prd.acme: two", "prd.acme: two"],
                               f"delta={res['delta']} count={res['ack'].get('count')} after={res['after']!r}")),
        _probe(PROBE_NAMES[4], _with_waiting, _sender_change,
               lambda r, res: (res["delta"] == 1
                               and res["ack"].get("replaced") is True
                               and res["after"].get("sender") == "create-prd"
                               and res["repeat_delta"] == 0
                               and res["repeat_ack"].get("duplicate") is True,
                               f"delta={res['delta']} sender={res['after'].get('sender')!r} "
                               f"repeat_delta={res['repeat_delta']}")),
        _probe(PROBE_NAMES[5], _with_waiting, _changed_note,
               lambda r, res: (res["delta"] == 1
                               and res["ack"].get("replaced") is True
                               and res["after"].get("ts") == res["before"].get("ts")
                               and res["waiting"] == ["prd.acme: corrected"],
                               f"delta={res['delta']} waiting={res['waiting']!r}")),
        _probe(PROBE_NAMES[6], _with_waiting, _retired_and_consumed,
               lambda r, res: (res["refused"].get("ok") is False
                               and res["refused"].get("retired") is True
                               and res["refused_delta"] == 0
                               and res["fresh"].get("ok") is True
                               and res["fresh"].get("replaced") is False
                               and res["fresh_waiting"] == ["other.run: hello"]
                               and res["spec_waiting"] == [],
                               f"refused={res['refused'].get('error')!r} "
                               f"fresh={res['fresh_waiting']!r} spec={res['spec_waiting']!r}")),
        _probe(PROBE_NAMES[7], _with_waiting, _survives_snapshot_loss,
               lambda r, res: (res["count"] == 1
                               and res["waiting"] == ["prd.acme: fixed note"]
                               and res["drift"] is True,
                               f"waiting={res['waiting']!r} drift={res['drift']!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: identical replacements append alert-edit events")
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
    print(f"handoff_replace_noop_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
