#!/usr/bin/env python3
"""bench_alert_cap_handoff_ledger — does alert cap eviction withdraw hand-offs?

    python3 scripts/bench/bench_alert_cap_handoff_ledger.py --samples docs/experiments/E-380/raw/samples.jsonl
    python3 scripts/bench/bench_alert_cap_handoff_ledger.py --broken   # rule-7 control

Probes:
  1. alert cap eviction removes the evicted hand-off's open_handoffs ledger entry
  2. consume after an evicted hand-off plus a fresh hand-off on the same receiver tallies exactly one
  3. chain_health reports one consumed handshake for that receiver
  4. preserved invariant: consuming a fresh hand-off still tallies one
  5. preserved invariant: an evicted non-handoff alert leaves the open hand-off ledger intact
  6. preserved invariant: the evicted alert's freshness metadata is still dropped while a fresh hand-off's ledger entry survives eviction
  7. preserved invariant: consume still returns only the live hand-off alert
  8. rebuild from the event log after the cap eviction derives the same ledger withdrawal and consumed tally

`--broken` restores the pre-fix cap eviction (alert popped, metadata dropped,
open_handoffs entry left behind), so the evicted signal is tallied as consumed.

The metric is `alert_cap_handoff_ledger_accuracy`.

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

THRESHOLD = "alert_cap_handoff_ledger_accuracy == 1.0"

CAP = 4
RECEIVER = "check-implementation-readiness"
SENDER = "research-experiment"

PROBE_NAMES = (
    "alert cap eviction removes the evicted hand-off's open_handoffs ledger entry",
    "consume after an evicted hand-off plus a fresh hand-off on the same receiver tallies exactly one",
    "chain_health reports one consumed handshake for that receiver",
    "preserved invariant: consuming a fresh hand-off still tallies one",
    "preserved invariant: an evicted non-handoff alert leaves the open hand-off ledger intact",
    "preserved invariant: the evicted alert's freshness metadata is still dropped while a fresh hand-off's ledger entry survives eviction",
    "preserved invariant: consume still returns only the live hand-off alert",
    "rebuild from the event log after the cap eviction derives the same ledger withdrawal and consumed tally",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="alert-cap-handoff-ledger-"))
    old_cap = bb.MAX_ALERTS
    bb.MAX_ALERTS = CAP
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
        bb.MAX_ALERTS = old_cap
        shutil.rmtree(root, ignore_errors=True)


def _handoff(root, note, receiver=RECEIVER, sender=SENDER):
    return bb.post_handoff(str(root), receiver, "E-001", note, sender=sender)


def _noise(root, n, prefix="noise"):
    for i in range(n):
        bb.post_alert(str(root), "session", "info", f"{prefix} {i}")


def _evict_old_handoff(root):
    _handoff(root, "old note")
    _noise(root, CAP)


def _ledger(root):
    return bb.read_board(str(root)).get("open_handoffs") or {}


def _consumed(root):
    return bb.read_board(str(root)).get("consumed") or {}


def _hop_consumed(root, sender=SENDER, receiver=RECEIVER):
    health = bb.chain_health(str(root))
    for hop in health.get("methodology_chain", []):
        if hop.get("from") == sender and hop.get("to") == receiver:
            return hop.get("consumed")
    return None


def _setup_evict_then_consume(root):
    _evict_old_handoff(root)
    _handoff(root, "fresh note")


def _setup_noise_then_handoff(root):
    bb.post_alert(str(root), "session", "info", "older noise")
    _handoff(root, "kept note")
    _noise(root, CAP - 1, prefix="newer")


def _evict_metadata_alert(root):
    res = bb.post_alert(str(root), "session", "info", "meta")
    mid = res.get("id")
    if not mid:
        return None
    bb.retire(str(root), mid, reason="old")
    _handoff(root, "fresh note")
    _noise(root, 2, prefix="flood")
    return mid


def _setup_evict_then_rebuild(root):
    _evict_old_handoff(root)
    _handoff(root, "fresh note")
    bb.rebuild(str(root))


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _evict_old_handoff, lambda r: None,
               lambda r, _res: (_ledger(r) == {},
                                f"ledger={_ledger(r)!r}")),
        _probe(PROBE_NAMES[1], _setup_evict_then_consume,
               lambda r: bb.consume_alerts(str(r), f"handoff.{RECEIVER}"),
               lambda r, _res: (_consumed(r) == {SENDER: {RECEIVER: 1}},
                                f"consumed={_consumed(r)!r}")),
        _probe(PROBE_NAMES[2], _setup_evict_then_consume,
               lambda r: bb.consume_alerts(str(r), f"handoff.{RECEIVER}"),
               lambda r, _res: (_hop_consumed(r) == 1,
                                f"hop_consumed={_hop_consumed(r)!r}")),
        _probe(PROBE_NAMES[3], lambda r: _handoff(r, "fresh note"),
               lambda r: bb.consume_alerts(str(r), f"handoff.{RECEIVER}"),
               lambda r, _res: (_consumed(r) == {SENDER: {RECEIVER: 1}},
                                f"consumed={_consumed(r)!r}")),
        _probe(PROBE_NAMES[4], _setup_noise_then_handoff, lambda r: None,
               lambda r, _res: (sum(len(v) for v in _ledger(r).values()) == 1
                                and len(_ledger(r).get(RECEIVER, [])) == 1,
                                f"ledger={_ledger(r)!r}")),
        _probe(PROBE_NAMES[5],
               lambda r: None,
               lambda r: _evict_metadata_alert(r),
               lambda r, noise_id: (noise_id is not None
                                    and noise_id not in bb.retired_map(str(r))
                                    and len(_ledger(r).get(RECEIVER, [])) == 1,
                                    f"noise_id={noise_id!r} "
                                    f"retired={noise_id in bb.retired_map(str(r)) if noise_id else None!r} "
                                    f"ledger={_ledger(r)!r}")),
        _probe(PROBE_NAMES[6], _setup_evict_then_consume,
               lambda r: bb.consume_alerts(str(r), f"handoff.{RECEIVER}"),
               lambda r, res: (len(res) == 1
                               and "fresh note" in str(res[0].get("text", "")),
                               f"returned={[a.get('text') for a in res]!r}")),
        _probe(PROBE_NAMES[7], _setup_evict_then_rebuild,
               lambda r: bb.consume_alerts(str(r), f"handoff.{RECEIVER}"),
               lambda r, _res: (_consumed(r) == {SENDER: {RECEIVER: 1}}
                                and _ledger(r) == {},
                                f"consumed={_consumed(r)!r} ledger={_ledger(r)!r}")),
    ]


def _pre_fix_drop(board, alert):
    if isinstance(alert, dict) and alert.get("id"):
        retired = board.get("retired")
        if isinstance(retired, dict):
            retired.pop(alert["id"], None)
        witness = board.get("witness")
        if isinstance(witness, dict):
            witness.pop(alert["id"], None)


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: cap eviction leaves the open hand-off ledger entry")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = bb._drop_evicted_alert
    if _BROKEN:
        bb._drop_evicted_alert = _pre_fix_drop
    try:
        results = _probes()
    finally:
        bb._drop_evicted_alert = original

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
    print(f"alert_cap_handoff_ledger_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
