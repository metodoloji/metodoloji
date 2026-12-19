#!/usr/bin/env python3
"""bench_expired_handoff_ledger — does TTL cleanup leave an expired hand-off in the ledger?

    python3 scripts/bench/bench_expired_handoff_ledger.py --samples docs/experiments/E-360/raw/samples.jsonl
    python3 scripts/bench/bench_expired_handoff_ledger.py --broken   # rule-7 control

Probes:
  1. TTL cleanup removes the expired alert's open_handoffs entry
  2. consume after an expired hand-off plus a fresh hand-off on the same receiver tallies exactly one
  3. chain_health reports one consumed handshake for that mixed receiver
  4. preserved invariant: consuming a fresh hand-off still tallies one
  5. preserved invariant: two fresh hand-offs on one receiver still tally two on consume
  6. preserved invariant: TTL cleanup keeps the ledger entry of a fresh hand-off
  7. preserved invariant: the expired alert is still absent after TTL cleanup
  8. rebuilding from the event log derives the same withdrawn ledger entry

`--broken` disables ledger withdrawal in TTL cleanup (the pre-fix path), so an
expired hand-off stays open and is folded into a later consume tally.

The metric is `expired_handoff_ledger_accuracy`.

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
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_fold as fold  # noqa: E402

THRESHOLD = "expired_handoff_ledger_accuracy == 1.0"

PROBE_NAMES = (
    "TTL cleanup removes the expired alert's open_handoffs entry",
    "consume after an expired hand-off plus a fresh hand-off on the same receiver tallies exactly one",
    "chain_health reports one consumed handshake for that mixed receiver",
    "preserved invariant: consuming a fresh hand-off still tallies one",
    "preserved invariant: two fresh hand-offs on one receiver still tally two on consume",
    "preserved invariant: TTL cleanup keeps the ledger entry of a fresh hand-off",
    "preserved invariant: the expired alert is still absent after TTL cleanup",
    "rebuilding from the event log derives the same withdrawn ledger entry",
)

_BROKEN = False
_OLD_TS = time.time() - 90000


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="expired-handoff-ledger-"))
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


def _age_last_handoff(root, receiver="ux"):
    board = bb.read_board(str(root))
    for alert in reversed(board["alerts"]):
        if alert.get("kind") == "handoff" and alert.get(
                "channel") == f"handoff.{receiver}":
            alert["ts"] = _OLD_TS
            break
    entries = (board.get("open_handoffs") or {}).get(receiver) or []
    if entries:
        entries[-1][1] = _OLD_TS
    bb._write_snapshot_atomic(bb.board_paths(str(root)), board)


def _expired_handoff(root):
    bb.write_key(str(root), "prd.acme", "ready", type_="state")
    bb.post_handoff(str(root), "ux", "prd.acme", "old")
    _age_last_handoff(root)


def _expired_then_fresh(root):
    _expired_handoff(root)
    bb.write_key(str(root), "prd.beta", "ready", type_="state")
    bb.post_handoff(str(root), "ux", "prd.beta", "new")


def _fresh_handoff(root):
    bb.write_key(str(root), "prd.acme", "ready", type_="state")
    bb.post_handoff(str(root), "ux", "prd.acme", "new")


def _two_fresh(root):
    bb.write_key(str(root), "prd.acme", "ready", type_="state")
    bb.write_key(str(root), "prd.beta", "ready", type_="state")
    bb.post_handoff(str(root), "ux", "prd.acme", "one")
    bb.post_handoff(str(root), "ux", "prd.beta", "two")


def _rebuild_expired(root):
    paths = bb.board_paths(str(root))
    os.makedirs(paths["dir"], exist_ok=True)
    bb._append_event(paths, {
        "event": "alert", "id": "a-old", "channel": "handoff.ux",
        "kind": "handoff", "text": "prd.acme: old", "ts": _OLD_TS})
    bb._append_event(paths, {
        "event": "write", "key": "x", "value": "1", "type": "note",
        "hot": False, "ts": _OLD_TS + 1})


def _trigger_cleanup(root):
    return bb.write_key(str(root), "trigger", "1")


def _consume_ux(root):
    return bb.consume_alerts(str(root), "handoff.ux")


def _rebuild(root):
    return bb.rebuild(str(root))


def _ledger_ux(root):
    return (bb.read_board(str(root)).get("open_handoffs") or {}).get("ux") or []


def _consumed_ux(root):
    board = bb.read_board(str(root))
    return sum(int((board.get("consumed") or {}).get(sender, {}).get("ux", 0))
               for sender in (board.get("consumed") or {}))


def _chain_consumed_ux(root):
    for row in bb.chain_health(str(root)).get("chain", []):
        if row.get("to") == "ux":
            return int(row.get("consumed", 0))
    return -1


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _expired_handoff, _trigger_cleanup,
               lambda r, _res: (len(_ledger_ux(r)) == 0,
                                f"ledger={len(_ledger_ux(r))}")),
        _probe(PROBE_NAMES[1], _expired_then_fresh, _consume_ux,
               lambda r, _res: (_consumed_ux(r) == 1,
                                f"consumed={_consumed_ux(r)}")),
        _probe(PROBE_NAMES[2], _expired_then_fresh, _consume_ux,
               lambda r, _res: (_chain_consumed_ux(r) == 1,
                                f"chain_consumed={_chain_consumed_ux(r)}")),
        _probe(PROBE_NAMES[3], _fresh_handoff, _consume_ux,
               lambda r, _res: (_consumed_ux(r) == 1,
                                f"consumed={_consumed_ux(r)}")),
        _probe(PROBE_NAMES[4], _two_fresh, _consume_ux,
               lambda r, _res: (_consumed_ux(r) == 2,
                                f"consumed={_consumed_ux(r)}")),
        _probe(PROBE_NAMES[5], _fresh_handoff, _trigger_cleanup,
               lambda r, _res: (len(_ledger_ux(r)) == 1,
                                f"ledger={len(_ledger_ux(r))}")),
        _probe(PROBE_NAMES[6], _expired_handoff, _trigger_cleanup,
               lambda r, _res: (
                   [a for a in bb.read_board(str(r))["alerts"]
                    if a.get("channel") == "handoff.ux"] == [],
                   "expired alert absent")),
        _probe(PROBE_NAMES[7], _rebuild_expired, _rebuild,
               lambda r, _res: (len(_ledger_ux(r)) == 0,
                                f"rebuilt_ledger={len(_ledger_ux(r))}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: TTL cleanup leaves the ledger entry open")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = fold._withdraw_open_alert
    if _BROKEN:
        fold._withdraw_open_alert = lambda board, alert: None
    try:
        results = _probes()
    finally:
        fold._withdraw_open_alert = original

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
    print(f"expired_handoff_ledger_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
