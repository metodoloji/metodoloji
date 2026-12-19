#!/usr/bin/env python3
"""bench_retired_channel_routing — can a retired channel still receive routed alerts?

    python3 scripts/bench/bench_retired_channel_routing.py --samples docs/experiments/E-356/raw/samples.jsonl
    python3 scripts/bench/bench_retired_channel_routing.py --broken   # rule-7 control

Probes:
  1. subscribe to a retired channel is refused
  2. a refused subscribe adds no subscription
  3. a matching write after the subscription channel is retired adds no alert
  4. a matching link on a retired subscription channel adds no alert
  5. preserved invariant: subscribe to an active channel still routes one alert on a matching write
  6. preserved invariant: a repeat subscribe on an active channel still reports created false
  7. preserved invariant: unsubscribe still removes a subscription on a retired channel
  8. preserved invariant: an unrelated retired key does not block subscribing to an active channel

`--broken` disables both retired-channel guards (the pre-fix path), so a
subscription lands on a retired channel and routing appends hidden alerts.

The metric is `retired_channel_routing_accuracy`.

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

THRESHOLD = "retired_channel_routing_accuracy == 1.0"

PROBE_NAMES = (
    "subscribe to a retired channel is refused",
    "a refused subscribe adds no subscription",
    "a matching write after the subscription channel is retired adds no alert",
    "a matching link on a retired subscription channel adds no alert",
    "preserved invariant: subscribe to an active channel still routes one alert on a matching write",
    "preserved invariant: a repeat subscribe on an active channel still reports created false",
    "preserved invariant: unsubscribe still removes a subscription on a retired channel",
    "preserved invariant: an unrelated retired key does not block subscribing to an active channel",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-channel-routing-"))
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


def _retired_stop(root):
    bb.retire(str(root), "stop", reason="done")


def _active(root):
    return None


def _noop(root):
    return None


def _write_stop(root):
    bb.subscribe(str(root), "w", "notes*", channel="stop")
    bb.retire(str(root), "stop", reason="done")


def _subscribe_stop(root):
    return bb.subscribe(str(root), "w", "notes*", channel="stop")


def _subscribe_active(root):
    return bb.subscribe(str(root), "w", "notes*", channel="stop")


def _write_matching(root):
    return bb.write_key(str(root), "notes1", "x")


def _write_after_retire(root):
    return bb.write_key(str(root), "notes1", "x")


def _link_after_retire(root):
    bb.subscribe(str(root), "w", "target", channel="stop")
    bb.retire(str(root), "stop", reason="done")
    return bb.link(str(root), "a", "target")


def _count_alerts(root, channel):
    return len([a for a in bb.read_board(str(root))["alerts"]
                if a.get("channel") == channel])


def _check_refused(root, result):
    ok = (result.get("ok") is False and result.get("retired") is True
          and "retired" in str(result.get("error", "")).lower())
    return ok, f"ack={result!r}"


def _check_no_subscription(root, result):
    return bb.read_board(str(root))["subscriptions"] == [], \
        f"subs={len(bb.read_board(str(root))['subscriptions'])}"


def _check_no_alert(root, result):
    n = _count_alerts(root, "stop")
    return n == 0, f"alerts={n}"


def _check_one_pending(root, result):
    n = _count_alerts(root, "stop")
    pending = len(bb.pending_alerts(str(root), "stop"))
    ok = result.get("ok") is True and n == 1 and pending == 1
    return ok, f"alerts={n} pending={pending}"


def _check_dedupe(root, result):
    second = bb.subscribe(str(root), "w", "notes*", channel="stop")
    ok = (result.get("created") is True and second.get("created") is False)
    return ok, f"first={result.get('created')} second={second.get('created')}"


def _check_unsubscribed(root, result):
    remaining = [s for s in bb.read_board(str(root))["subscriptions"]
                 if s["watcher"] == "w"]
    ok = result.get("ok") is True and result.get("removed") == 1 and not remaining
    return ok, f"removed={result.get('removed')} remaining={len(remaining)}"


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_stop, _subscribe_stop, _check_refused),
        _probe(PROBE_NAMES[1], _retired_stop, _subscribe_stop,
               _check_no_subscription),
        _probe(PROBE_NAMES[2], _write_stop, _write_after_retire, _check_no_alert),
        _probe(PROBE_NAMES[3], _noop, _link_after_retire, _check_no_alert),
        _probe(PROBE_NAMES[4], _active,
               lambda r: (bb.subscribe(str(r), "w", "notes*", channel="stop"),
                          _write_matching(r))[0],
               _check_one_pending),
        _probe(PROBE_NAMES[5], _active, _subscribe_active, _check_dedupe),
        _probe(PROBE_NAMES[6], _write_stop,
               lambda r: bb.unsubscribe(str(r), "w", "notes*", channel="stop"),
               _check_unsubscribed),
        _probe(PROBE_NAMES[7],
               lambda r: bb.retire(str(r), "unrelated", reason="done"),
               _subscribe_active,
               lambda r, res: (
                   res.get("ok") is True
                   and res.get("created") is True
                   and len(bb.read_board(str(r))["subscriptions"]) == 1,
                   f"ack={res!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: disable the retired-channel guards")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = bb._alert_channel_allowed
    if _BROKEN:
        bb._alert_channel_allowed = lambda board, channel: True
    try:
        results = _probes()
    finally:
        bb._alert_channel_allowed = original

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
    print(f"retired_channel_routing_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
