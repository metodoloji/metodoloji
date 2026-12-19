#!/usr/bin/env python3
"""bench_retired_alert_dedupe — does a retired alert still suppress an identical new one?

    python3 scripts/bench/bench_retired_alert_dedupe.py --samples docs/experiments/E-358/raw/samples.jsonl
    python3 scripts/bench/bench_retired_alert_dedupe.py --broken   # rule-7 control

Probes:
  1. re-posting the same dedup-kind alert after retiring the first creates a live alert
  2. the retired duplicate post is not reported as duplicate
  3. routing the same alert text after retiring the routed alert creates a new live alert
  4. preserved invariant: re-posting an identical active dedup-kind alert still reports duplicate true
  5. preserved invariant: an active duplicate adds no second alert
  6. preserved invariant: routing the same text twice while the first is active adds only one alert
  7. preserved invariant: a retired alert does not let a post bypass a retired channel
  8. preserved invariant: an unrelated retired key does not affect dedupe

`--broken` disables the retired predicate in both dedupe checks (the pre-fix
path), so a hidden retired alert suppresses the fresh one.

The metric is `retired_alert_dedupe_accuracy`.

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

THRESHOLD = "retired_alert_dedupe_accuracy == 1.0"

PROBE_NAMES = (
    "re-posting the same dedup-kind alert after retiring the first creates a live alert",
    "the retired duplicate post is not reported as duplicate",
    "routing the same alert text after retiring the routed alert creates a new live alert",
    "preserved invariant: re-posting an identical active dedup-kind alert still reports duplicate true",
    "preserved invariant: an active duplicate adds no second alert",
    "preserved invariant: routing the same text twice while the first is active adds only one alert",
    "preserved invariant: a retired alert does not let a post bypass a retired channel",
    "preserved invariant: an unrelated retired key does not affect dedupe",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-alert-dedupe-"))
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


def _retired_dedup_alert(root):
    ack = bb.post_alert(str(root), "session", "witness_stale", "same text")
    bb.retire(str(root), ack["id"], reason="withdrawn")


def _active_dedup_alert(root):
    bb.post_alert(str(root), "session", "witness_stale", "same text")


def _retired_routed_alert(root):
    bb.subscribe(str(root), "w", "notes*", channel="stop")
    bb.write_key(str(root), "notes1", "a")
    stop = [a for a in bb.read_board(str(root))["alerts"]
            if a["channel"] == "stop"][0]
    bb.retire(str(root), stop["id"], reason="seen")


def _active_routed_alert(root):
    bb.subscribe(str(root), "w", "notes*", channel="stop")
    bb.write_key(str(root), "notes1", "a")


def _post_same(root):
    return bb.post_alert(str(root), "session", "witness_stale", "same text")


def _route_again(root):
    return bb.write_key(str(root), "notes1", "b")


def _post_retired_channel(root):
    return bb.post_alert(str(root), "stop", "info", "note")


def _check_live(root, result):
    live = [a for a in bb.pending_alerts(str(root), "session")
            if a.get("kind") == "witness_stale"]
    ok = result.get("ok") is True and len(live) == 1
    return ok, f"ack={result!r} live={len(live)}"


def _check_not_duplicate(root, result):
    ok = result.get("duplicate") is not True
    return ok, f"duplicate={result.get('duplicate')!r}"


def _check_new_routed(root, result):
    routed = [a for a in bb.pending_alerts(str(root), "stop")
              if a.get("kind") == "update"]
    ok = result.get("ok") is True and len(routed) == 1
    return ok, f"live_routed={len(routed)}"


def _check_active_duplicate(root, result):
    ok = result.get("duplicate") is True
    return ok, f"duplicate={result.get('duplicate')!r}"


def _check_one_active_alert(root, result):
    stored = [a for a in bb.read_board(str(root))["alerts"]
              if a.get("channel") == "session"
              and a.get("kind") == "witness_stale"]
    ok = len(stored) == 1
    return ok, f"stored={len(stored)}"


def _check_one_routed(root, result):
    routed = [a for a in bb.pending_alerts(str(root), "stop")
              if a.get("kind") == "update"]
    ok = len(routed) == 1
    return ok, f"live_routed={len(routed)}"


def _check_refused(root, result):
    ok = result.get("ok") is False and result.get("retired") is True
    return ok, f"ack={result!r}"


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_dedup_alert, _post_same, _check_live),
        _probe(PROBE_NAMES[1], _retired_dedup_alert, _post_same,
               _check_not_duplicate),
        _probe(PROBE_NAMES[2], _retired_routed_alert, _route_again,
               _check_new_routed),
        _probe(PROBE_NAMES[3], _active_dedup_alert, _post_same,
               _check_active_duplicate),
        _probe(PROBE_NAMES[4], _active_dedup_alert, _post_same,
               _check_one_active_alert),
        _probe(PROBE_NAMES[5], _active_routed_alert, _route_again,
               _check_one_routed),
        _probe(PROBE_NAMES[6],
               lambda r: bb.retire(str(r), "stop", reason="done"),
               _post_retired_channel, _check_refused),
        _probe(PROBE_NAMES[7],
               lambda r: bb.retire(str(r), "E-900", reason="superseded"),
               _post_same, _check_live),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: raw dedupe checks that see retired alerts")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = bb._alert_is_duplicate
    if _BROKEN:
        bb._alert_is_duplicate = lambda board, alert, channel, kind, text: (
            alert.get("channel") == channel and alert.get("kind") == kind
            and alert.get("text") == text)
    try:
        results = _probes()
    finally:
        bb._alert_is_duplicate = original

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
    print(f"retired_alert_dedupe_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
