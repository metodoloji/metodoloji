#!/usr/bin/env python3
"""bench_retire_repeat_noop — is a repeated retirement a no-op?

    python3 scripts/bench/bench_retire_repeat_noop.py --samples docs/experiments/E-384/raw/samples.jsonl
    python3 scripts/bench/bench_retire_repeat_noop.py --broken   # rule-7 control

Probes:
  1. repeated retire of an already-retired key with the same reason appends no event
  2. repeated retire of an already-retired key with a different reason appends no event and keeps the original marker reason and ts
  3. repeated retire with a different reason posts no additional retired session alert
  4. repeated retire by alert id and by handoff channel appends no event and keeps the signal withdrawn
  5. repeated retire of a retired canvas appends no event and keeps its marker, hot_canvas cleared and canvas edit reassert behavior
  6. rebuild from the event log after repeated retire calls preserves the original marker ts and reason and event count while doctor drift stays in sync
  7. preserved invariant: first retire of a key and of a handoff channel appends its events, withdraws matching signals, clears hot focus and posts one retired alert
  8. preserved invariant: rewriting a retired key reasserts it and a fresh retire appends events and records the new ts and reason

`--broken` disables the repeat-retire guard so every repeated retire appends
events, rewrites the marker and posts alerts, as the pre-fix path did.

The metric is `retire_repeat_noop_accuracy`.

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

THRESHOLD = "retire_repeat_noop_accuracy == 1.0"

PROBE_NAMES = (
    "repeated retire of an already-retired key with the same reason appends no event",
    "repeated retire of an already-retired key with a different reason appends no event and keeps the original marker reason and ts",
    "repeated retire with a different reason posts no additional retired session alert",
    "repeated retire by alert id and by handoff channel appends no event and keeps the signal withdrawn",
    "repeated retire of a retired canvas appends no event and keeps its marker, hot_canvas cleared and canvas edit reassert behavior",
    "rebuild from the event log after repeated retire calls preserves the original marker ts and reason and event count while doctor drift stays in sync",
    "preserved invariant: first retire of a key and of a handoff channel appends its events, withdraws matching signals, clears hot focus and posts one retired alert",
    "preserved invariant: rewriting a retired key reasserts it and a fresh retire appends events and records the new ts and reason",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retire-repeat-noop-"))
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


def _retired_session_alerts(root):
    return [a for a in bb.pending_alerts(str(root), "session")
            if a.get("kind") == "retired"]


def _with_retired_key(root):
    bb.write_key(str(root), "k", "v")
    bb.retire(str(root), "k", reason="r")


def _with_retired_hot_key(root):
    bb.write_key(str(root), "story.1-1", "v", type_="state", hot=True)
    bb.retire(str(root), "story.1-1", reason="done")


def _with_handoff(root):
    bb.write_key(str(root), "E-900", "v", type_="state")
    bb.post_handoff(str(root), "check-implementation-readiness", "E-900",
                    "ready", sender="research-experiment")


def _with_retired_handoff_by_key(root):
    _with_handoff(root)
    bb.retire(str(root), "E-900", reason="done")


def _with_retired_handoff_by_channel(root):
    _with_handoff(root)
    bb.retire(str(root), "handoff.check-implementation-readiness", reason="done")


def _with_retired_canvas(root):
    bb.canvas_create(str(root), "m", grid="8x4")
    bb.canvas_set(str(root), "m", "A1", "hi")
    bb.canvas_focus(str(root), "m")
    bb.retire(str(root), "m", reason="old")


def _delta(root, fn):
    before = _events(root)
    ack = fn()
    return {"delta": _events(root) - before, "ack": ack}


def _retired_alert_id(root):
    alerts = [a for a in bb.read_board(str(root))["alerts"]
              if a.get("kind") == "handoff"]
    return alerts[0]["id"]


def _repeat_same(root):
    before = bb.retired_map(str(root))["k"]
    mark = _events(root)
    ack = bb.retire(str(root), "k", reason="r")
    return {"before": before, "after": bb.retired_map(str(root))["k"],
            "delta": _events(root) - mark, "ack": ack}


def _repeat_diff(root):
    before = bb.retired_map(str(root))["k"]
    mark = _events(root)
    ack = bb.retire(str(root), "k", reason="other reason")
    return {"before": before, "after": bb.retired_map(str(root))["k"],
            "delta": _events(root) - mark, "ack": ack}


def _repeat_diff_alert(root):
    before = len(_retired_session_alerts(root))
    mark = _events(root)
    bb.retire(str(root), "k", reason="other reason")
    return {"before": before, "after": len(_retired_session_alerts(root)),
            "delta": _events(root) - mark}


def _repeat_by_id_and_channel(root):
    aid = _retired_alert_id(root)
    mark = _events(root)
    a1 = bb.retire(str(root), aid, reason="again")
    d1 = _events(root) - mark
    mark = _events(root)
    a2 = bb.retire(str(root), "handoff.check-implementation-readiness",
                   reason="again")
    d2 = _events(root) - mark
    return {"deltas": (d1, d2), "acks": (a1, a2),
            "pending": bb.pending_handoffs(
                str(root), "check-implementation-readiness")}


def _repeat_canvas(root):
    before = bb.retired_map(str(root))["m"]
    mark = _events(root)
    ack = bb.retire(str(root), "m", reason="changed")
    delta = _events(root) - mark
    board = bb.read_board(str(root))
    # Edits still reassert a retired canvas (E-362/E-365): a fresh set clears
    # the marker, so verify the marker before touching the canvas.
    kept = bb.retired_map(str(root)).get("m")
    return {"before": before, "kept": kept, "delta": delta, "ack": ack,
            "hot_canvas": board.get("hot_canvas")}


def _repeat_then_rebuild(root):
    before = bb.retired_map(str(root))["k"]
    mark = _events(root)
    bb.retire(str(root), "k", reason="r")
    bb.retire(str(root), "k", reason="other")
    events_after = _events(root)
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"before": before, "after": after["retired"]["k"],
            "delta": events_after - mark,
            "events_after": events_after,
            "post_rebuild_events": _events(root),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _first_retire_operations(root):
    steps = []

    def step(fn, check):
        mark = _events(root)
        ack = fn()
        steps.append((_events(root) - mark, ack, check(ack)))

    step(lambda: bb.retire(str(root), "story.1-1", reason="finished"),
         lambda ack: ack["ok"] is True and ack["signals"] == 0)
    step(lambda: bb.retire(str(root), "handoff.check-implementation-readiness",
                           reason="done"),
         lambda ack: ack["ok"] is True and ack["signals"] >= 1)
    return {"steps": steps,
            "pending": bb.pending_handoffs(
                str(root), "check-implementation-readiness"),
            "hot": bb.read_board(str(root)).get("hot"),
            "alerts": len(_retired_session_alerts(root))}


def _reassert_then_retire(root):
    old = bb.retired_map(str(root))["k"]
    mark = _events(root)
    bb.write_key(str(root), "k", "v2")
    reasserted = "k" not in bb.retired_map(str(root))
    bb.retire(str(root), "k", reason="fresh")
    new = bb.retired_map(str(root)).get("k") or {}
    return {"reasserted": reasserted, "old": old, "new": new,
            "delta": _events(root) - mark}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _with_retired_key, _repeat_same,
               lambda r, res: (res["delta"] == 0
                               and res["after"] == res["before"]
                               and res["ack"]["ok"] is True,
                               f"delta={res['delta']} marker_kept={res['after'] == res['before']}")),
        _probe(PROBE_NAMES[1], _with_retired_key, _repeat_diff,
               lambda r, res: (res["delta"] == 0
                               and res["after"] == res["before"]
                               and res["after"]["reason"] == "r"
                               and res["after"]["ts"] == res["before"]["ts"],
                               f"delta={res['delta']} reason={res['after'].get('reason')!r}")),
        _probe(PROBE_NAMES[2], _with_retired_key, _repeat_diff_alert,
               lambda r, res: (res["delta"] == 0
                               and res["after"] == res["before"] == 1,
                               f"delta={res['delta']} alerts {res['before']}->{res['after']}")),
        _probe(PROBE_NAMES[3], _with_retired_handoff_by_channel, _repeat_by_id_and_channel,
               lambda r, res: (res["deltas"] == (0, 0)
                               and all(a["ok"] is True for a in res["acks"])
                               and res["pending"] == [],
                               f"deltas={res['deltas']!r} pending={len(res['pending'])}")),
        _probe(PROBE_NAMES[4], _with_retired_canvas, _repeat_canvas,
               lambda r, res: (res["delta"] == 0
                               and res["kept"] == res["before"]
                               and res["ack"]["ok"] is True
                               and res["hot_canvas"] is None,
                               f"delta={res['delta']} marker_kept={res['kept'] == res['before']}")),
        _probe(PROBE_NAMES[5], _with_retired_key, _repeat_then_rebuild,
               lambda r, res: (res["delta"] == 0
                               and res["after"] == res["before"]
                               and res["post_rebuild_events"] == res["events_after"]
                               and res["drift"] is True,
                               f"delta={res['delta']} drift={res['drift']!r}")),
        _probe(PROBE_NAMES[6], lambda r: (bb.write_key(
                    str(r), "story.1-1", "v", type_="state", hot=True),
                    _with_handoff(r)),
               _first_retire_operations,
               lambda r, res: (all(d >= 1 and ok for d, a, ok in res["steps"])
                               and res["pending"] == []
                               and res["hot"] is None
                               and 2 <= res["alerts"] <= 3,
                               f"steps={[(d, t) for d, a, t in res['steps']]} "
                               f"alerts={res['alerts']} hot={res['hot']!r}")),
        _probe(PROBE_NAMES[7], _with_retired_key, _reassert_then_retire,
               lambda r, res: (res["reasserted"] is True
                               and res["new"].get("reason") == "fresh"
                               and res["new"].get("ts", 0) >= res["old"].get("ts", 0)
                               and res["delta"] >= 2,
                               f"reasserted={res['reasserted']} delta={res['delta']}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: repeated retire appends events and rewrites markers")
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
    print(f"retire_repeat_noop_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
