#!/usr/bin/env python3
"""bench_retired_handoff_ledger — does a retired hand-off stay in the open ledger?

    python3 scripts/bench/bench_retired_handoff_ledger.py --samples docs/experiments/E-359/raw/samples.jsonl
    python3 scripts/bench/bench_retired_handoff_ledger.py --broken   # rule-7 control

Probes:
  1. retiring a hand-off by id removes its open_handoffs entry
  2. consume after retiring by id does not add to the consumed tally
  3. chain_health reports no consumed handshake for the retired signal
  4. retiring a handoff channel clears its receiver's open ledger
  5. retiring the cited key withdraws the hand-off ledger entry
  6. preserved invariant: consuming an active hand-off still tallies one consumed handshake
  7. with two hand-offs on one receiver, retiring one leaves only the live one and consume tallies exactly one
  8. preserved invariant: an unrelated retirement leaves the open hand-off ledger intact
  9. rebuilding from the event log derives the same ledger withdrawal

`--broken` disables the ledger withdrawal in the retire fold (the pre-fix
path), so a retired signal remains open and is later tallied as consumed.

The metric is `retired_handoff_ledger_accuracy`.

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

THRESHOLD = "retired_handoff_ledger_accuracy == 1.0"

PROBE_NAMES = (
    "retiring a hand-off by id removes its open_handoffs entry",
    "consume after retiring by id does not add to the consumed tally",
    "chain_health reports no consumed handshake for the retired signal",
    "retiring a handoff channel clears its receiver's open ledger",
    "retiring the cited key withdraws the hand-off ledger entry",
    "preserved invariant: consuming an active hand-off still tallies one consumed handshake",
    "with two hand-offs on one receiver, retiring one leaves only the live one and consume tallies exactly one",
    "preserved invariant: an unrelated retirement leaves the open hand-off ledger intact",
    "rebuilding from the event log derives the same ledger withdrawal",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-handoff-ledger-"))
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


def _retired_by_id(root):
    bb.write_key(str(root), "story.1-1", "ready", type_="state")
    ack = bb.post_handoff(str(root), "code-review", "story.1-1", "draft",
                          sender="dev-story")
    bb.retire(str(root), ack["id"], reason="withdrawn")


def _retired_channel(root):
    bb.write_key(str(root), "prd.acme", "ready", type_="state")
    bb.post_handoff(str(root), "code-review", "prd.acme", "draft")
    bb.retire(str(root), "handoff.code-review", reason="done")


def _retired_key(root):
    bb.write_key(str(root), "prd.acme", "ready", type_="state")
    bb.post_handoff(str(root), "code-review", "prd.acme", "draft")
    bb.retire(str(root), "prd.acme", reason="superseded")


def _active_handoff(root):
    bb.write_key(str(root), "prd.acme", "ready", type_="state")
    bb.post_handoff(str(root), "code-review", "prd.acme", "draft")


def _mixed(root):
    bb.write_key(str(root), "prd.acme", "ready", type_="state")
    bb.write_key(str(root), "prd.beta", "ready", type_="state")
    old = bb.post_handoff(str(root), "code-review", "prd.acme", "old")
    bb.post_handoff(str(root), "code-review", "prd.beta", "live")
    bb.retire(str(root), old["id"], reason="withdrawn")


def _unrelated_retire(root):
    bb.write_key(str(root), "prd.acme", "ready", type_="state")
    bb.post_handoff(str(root), "code-review", "prd.acme", "draft")
    bb.write_key(str(root), "decision.old", "old", type_="decision")
    bb.retire(str(root), "decision.old", reason="superseded")


def _noop(root):
    return None


def _consume_review(root):
    return bb.consume_alerts(str(root), "handoff.code-review")


def _rebuild(root):
    return bb.rebuild(str(root))


def _ledger_total(root):
    ledger = bb.read_board(str(root)).get("open_handoffs") or {}
    return sum(len(v) for v in ledger.values() if isinstance(v, list))


def _consumed_review(root):
    board = bb.read_board(str(root))
    return sum(int((board.get("consumed") or {}).get(sender, {}).get(
        "code-review", 0)) for sender in (board.get("consumed") or {}))


def _chain_consumed_review(root):
    for row in bb.chain_health(str(root)).get("chain", []):
        if row.get("to") == "code-review":
            return int(row.get("consumed", 0))
    return -1


def _run_retire_by_id_then_consume(root):
    _retired_by_id(root)
    return _consume_review(root)


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_by_id, _noop,
               lambda r, _res: (_ledger_total(r) == 0,
                                f"open={_ledger_total(r)}")),
        _probe(PROBE_NAMES[1], _retired_by_id, _consume_review,
               lambda r, _res: (_consumed_review(r) == 0,
                                f"consumed={_consumed_review(r)}")),
        _probe(PROBE_NAMES[2], _retired_by_id, _consume_review,
               lambda r, _res: (_chain_consumed_review(r) == 0,
                                f"chain_consumed={_chain_consumed_review(r)}")),
        _probe(PROBE_NAMES[3], _retired_channel, _noop,
               lambda r, _res: (_ledger_total(r) == 0,
                                f"open={_ledger_total(r)}")),
        _probe(PROBE_NAMES[4], _retired_key, _noop,
               lambda r, _res: (_ledger_total(r) == 0,
                                f"open={_ledger_total(r)}")),
        _probe(PROBE_NAMES[5], _active_handoff, _consume_review,
               lambda r, _res: (_consumed_review(r) == 1
                                and _ledger_total(r) == 0,
                                f"consumed={_consumed_review(r)} open={_ledger_total(r)}")),
        _probe(PROBE_NAMES[6], _mixed, _consume_review,
               lambda r, _res: (_consumed_review(r) == 1
                                and _ledger_total(r) == 0,
                                f"consumed={_consumed_review(r)} open={_ledger_total(r)}")),
        _probe(PROBE_NAMES[7], _unrelated_retire, _consume_review,
               lambda r, _res: (_consumed_review(r) == 1,
                                f"consumed={_consumed_review(r)}")),
        _probe(PROBE_NAMES[8], _retired_by_id, _rebuild,
               lambda r, _res: (_ledger_total(r) == 0,
                                f"rebuilt_open={_ledger_total(r)}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: no ledger withdrawal in the retire fold")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = fold._withdraw_open_handoff
    if _BROKEN:
        fold._withdraw_open_handoff = lambda board, target: None
    try:
        results = _probes()
    finally:
        fold._withdraw_open_handoff = original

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
    print(f"retired_handoff_ledger_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
