#!/usr/bin/env python3
"""bench_retired_channel_subscriptions — does retiring a channel withdraw its subscriptions?

    python3 scripts/bench/bench_retired_channel_subscriptions.py --samples docs/experiments/E-369/raw/samples.jsonl
    python3 scripts/bench/bench_retired_channel_subscriptions.py --broken   # rule-7 control

Probes:
  1. retiring a channel removes a subscription targeting it from the board subscription plane
  2. stats and compact_context count no subscription after the channel retire
  3. rebuild from the event log after the channel retire keeps the subscription withdrawn
  4. retiring a channel removes every subscription targeting it
  5. preserved invariant: retiring a key or canvas keeps unrelated live subscriptions
  6. preserved invariant: an active channel subscription still routes its alert
  7. preserved invariant: subscribe on an active channel still creates a watch and routes
  8. preserved invariant: retiring one channel leaves subscriptions on another channel intact

`--broken` disables channel-subscription withdrawal in the retire fold (the
pre-fix path), so dead watches stay in the subscription plane and are counted.

The metric is `retired_channel_subscription_accuracy`.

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
from modules import blackboard_fold as fold  # noqa: E402

THRESHOLD = "retired_channel_subscription_accuracy == 1.0"

PROBE_NAMES = (
    "retiring a channel removes a subscription targeting it from the board subscription plane",
    "stats and compact_context count no subscription after the channel retire",
    "rebuild from the event log after the channel retire keeps the subscription withdrawn",
    "retiring a channel removes every subscription targeting it",
    "preserved invariant: retiring a key or canvas keeps unrelated live subscriptions",
    "preserved invariant: an active channel subscription still routes its alert",
    "preserved invariant: subscribe on an active channel still creates a watch and routes",
    "preserved invariant: retiring one channel leaves subscriptions on another channel intact",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-channel-subs-"))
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


def _one_on_channel(root):
    bb.write_key(str(root), "k", "v")
    bb.subscribe(str(root), "w", "k", channel="notes")


def _one_then_retire(root):
    _one_on_channel(root)
    bb.retire(str(root), "notes", reason="stop")


def _many_then_retire(root):
    bb.write_key(str(root), "k", "v")
    bb.subscribe(str(root), "w1", "k", channel="notes")
    bb.subscribe(str(root), "w2", "k", channel="notes")
    bb.subscribe(str(root), "w3", "other", channel="notes")
    bb.retire(str(root), "notes", reason="stop")


def _live_with_key_and_canvas(root):
    bb.write_key(str(root), "k", "v")
    bb.subscribe(str(root), "w", "k", channel="notes")
    bb.canvas_create(str(root), "m")


def _active_channel(root):
    bb.write_key(str(root), "k", "v")
    bb.subscribe(str(root), "w", "k", channel="notes")


def _two_channels(root):
    bb.write_key(str(root), "k", "v")
    bb.subscribe(str(root), "w1", "k", channel="notes")
    bb.subscribe(str(root), "w2", "k", channel="other")


def _subs(root):
    return bb.read_board(str(root))["subscriptions"]


def _alerts(root, channel="notes"):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == channel and a.get("kind") == "update"]


def _write_and_route(root):
    return bb.write_key(str(root), "k", "v2")


def _retire_key_and_canvas(root):
    bb.retire(str(root), "k", reason="key done")
    bb.retire(str(root), "m", reason="canvas done")


def _subscribe_live(root):
    return bb.subscribe(str(root), "w2", "k", channel="other")


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _one_then_retire, lambda r: None,
               lambda r, _res: (_subs(r) == [],
                                f"subs={len(_subs(r))}")),
        _probe(PROBE_NAMES[1], _one_then_retire,
               lambda r: (bb.stats(str(r)), bb.compact_context(str(r))),
               lambda r, res: (res[0]["subscriptions"] == 0
                               and res[1]["subscriptions"] == 0,
                               f"stats={res[0]['subscriptions']} ctx={res[1]['subscriptions']}")),
        _probe(PROBE_NAMES[2], _one_then_retire, lambda r: bb.rebuild(str(r)),
               lambda r, _res: (_subs(r) == [],
                                f"rebuilt subs={len(_subs(r))}")),
        _probe(PROBE_NAMES[3], _many_then_retire, lambda r: None,
               lambda r, _res: (_subs(r) == [],
                                f"subs={len(_subs(r))}")),
        _probe(PROBE_NAMES[4], _live_with_key_and_canvas,
               lambda r: _retire_key_and_canvas(r),
               lambda r, _res: (len(_subs(r)) == 1
                                and _subs(r)[0].get("channel") == "notes",
                                f"subs={len(_subs(r))}")),
        _probe(PROBE_NAMES[5], _active_channel, _write_and_route,
               lambda r, _res: (len(_alerts(r)) == 1,
                                f"alerts={len(_alerts(r))}")),
        _probe(PROBE_NAMES[6], _one_on_channel, _subscribe_live,
               lambda r, res: (res.get("ok") is True
                               and res.get("created") is True
                               and len(_subs(r)) == 2,
                               f"ok={res.get('ok')!r} subs={len(_subs(r))}")),
        _probe(PROBE_NAMES[7], _two_channels,
               lambda r: bb.retire(str(r), "notes", reason="stop"),
               lambda r, _res: (len(_subs(r)) == 1
                                and _subs(r)[0].get("channel") == "other",
                                f"subs={[s.get('channel') for s in _subs(r)]}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: retired channel keeps its subscriptions")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = fold._withdraw_channel_subscriptions
    if _BROKEN:
        fold._withdraw_channel_subscriptions = lambda board, target: None
    try:
        results = _probes()
    finally:
        fold._withdraw_channel_subscriptions = original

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
    print(f"retired_channel_subscription_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
