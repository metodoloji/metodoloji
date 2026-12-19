#!/usr/bin/env python3
"""bench_board_drift_freshness_planes — does drift see the freshness planes?

    python3 scripts/bench/bench_board_drift_freshness_planes.py --samples docs/experiments/E-335/raw/samples.jsonl
    python3 scripts/bench/bench_board_drift_freshness_planes.py --broken   # rule-7 control

Probes:
  1. a snapshot-only retired marker is drift
  2. a replay-only retired marker is drift
  3. a snapshot-only witness entry is drift
  4. a snapshot-only watcher entry is drift
  5. a snapshot-only contribution is drift
  6. preserved invariant: a fresh event-sourced board is in sync
  7. preserved invariant: an expired handoff stays in sync by TTL

`--broken` swaps in the pre-fix comparator that omitted retired, witness,
watchers and contributions.

The metric is `board_drift_plane_accuracy`.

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
from modules import blackboard_diagnostics as diag  # noqa: E402

TTL = bb.HANDOFF_SIGNAL_TTL_SECONDS

THRESHOLD = "board_drift_plane_accuracy == 1.0"

PROBE_NAMES = (
    "a snapshot-only retired marker is drift",
    "a replay-only retired marker is drift",
    "a snapshot-only witness entry is drift",
    "a snapshot-only watcher entry is drift",
    "a snapshot-only contribution is drift",
    "preserved invariant: a fresh event-sourced board is in sync",
    "preserved invariant: an expired handoff stays in sync by TTL",
)

_BROKEN = False


def _pre_fix_norm(board: dict, now: float) -> dict:
    keys = {k: v for k, v in board["keys"].items() if v.get("type") != "tool"}
    alerts = [
        a for a in board.get("alerts", [])
        if not (a.get("kind") == "handoff"
                and now - float(a.get("ts", 0.0) or 0.0) > TTL)
    ]
    return {"keys": keys, "tags": board["tags"],
            "canvases": board["canvases"],
            "consumed": board.get("consumed", {}),
            "open_handoffs": board.get("open_handoffs", {}),
            "links": board["links"], "subscriptions": board["subscriptions"],
            "alerts": alerts, "hot": board["hot"],
            "hot_canvas": board["hot_canvas"]}


def _pre_fix_drift(paths: dict, board: dict) -> dict:
    replay = bb._replay_events(paths)
    now = time.time()
    in_sync = _pre_fix_norm(replay, now) == _pre_fix_norm(board, now)
    return {"in_sync": in_sync, "status": "ok" if in_sync else "warn"}


def _tamper_snapshot(root: pathlib.Path, mutate) -> None:
    p = bb.board_paths(str(root))
    snap = bb._read_snapshot(p)
    mutate(snap)
    bb._write_snapshot_atomic(p, snap)


def _append_event(root: pathlib.Path, event: dict) -> None:
    p = bb.board_paths(str(root))
    with pathlib.Path(p["events"]).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")


def _setup_retired_snapshot(root: pathlib.Path) -> None:
    bb.write_key(str(root), "story.1-1", "run", type_="state")
    bb.retire(str(root), "story.1-1", reason="finished")
    _tamper_snapshot(root, lambda b: b["retired"].clear())


def _setup_retired_replay(root: pathlib.Path) -> None:
    bb.write_key(str(root), "story.1-1", "run", type_="state")
    _append_event(root, {"event": "retire", "target": "story.1-1",
                         "reason": "finished", "ts": time.time()})


def _setup_witness(root: pathlib.Path) -> None:
    bb.write_key(str(root), "story.1-1", "run", type_="state")
    _tamper_snapshot(root, lambda b: b["witness"].__setitem__(
        "ghost.key", {"commit": "abc", "tree": "t", "scope": "s", "ts": 1.0}))


def _setup_watcher(root: pathlib.Path) -> None:
    bb.write_key(str(root), "story.1-1", "run", type_="state", hot=True)
    _tamper_snapshot(root, lambda b: b["watchers"].__setitem__(
        "ghost.stage", 1.0))


def _setup_contribution(root: pathlib.Path) -> None:
    bb.add_contribution(str(root), "tester", "fixture contribution")
    _tamper_snapshot(root, lambda b: b["contributions"].append(
        {"who": "ghost", "what": "not in replay", "ts": 1.0}))


def _setup_fresh(root: pathlib.Path) -> None:
    bb.write_key(str(root), "story.1-1", "run", type_="state", hot=True)
    bb.write_key(str(root), "decision.scoped", "use x", type_="decision")
    bb.link(str(root), "decision.scoped", "story.1-1", relation="informs")
    bb.retire(str(root), "decision.scoped", reason="done")
    bb.add_contribution(str(root), "tester", "fresh contribution")


def _setup_expired_handoff(root: pathlib.Path) -> None:
    bb.post_alert(str(root), "handoff.test", "handoff", "E-999: fixture")
    old_ts = time.time() - TTL - 3600
    p = bb.board_paths(str(root))
    events = pathlib.Path(p["events"])
    rewritten = []
    for line in events.read_text(encoding="utf-8").splitlines():
        ev = json.loads(line)
        if ev.get("event") == "alert" and ev.get("kind") == "handoff":
            ev["ts"] = old_ts
        rewritten.append(json.dumps(ev))
    events.write_text("\n".join(rewritten) + "\n", encoding="utf-8")

    def age(snap):
        for alert in snap.get("alerts", []):
            if alert.get("kind") == "handoff":
                alert["ts"] = old_ts
        for entries in snap.get("open_handoffs", {}).values():
            for entry in entries:
                if isinstance(entry, list) and len(entry) > 1:
                    entry[-1] = old_ts

    _tamper_snapshot(root, age)


def _probe(name: str, setup, expect_sync: bool) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="drift-planes-"))
    original = diag._doctor_drift
    try:
        setup(root)
        if _BROKEN:
            diag._doctor_drift = _pre_fix_drift
        doc = diag.doctor(str(root))
        drift = (doc.get("checks") or {}).get("drift") or {}
        in_sync = drift.get("in_sync")
        return {"check": name, "ok": in_sync is expect_sync,
                "detail": f"in_sync={in_sync!r}",
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        diag._doctor_drift = original
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _setup_retired_snapshot, False),
        _probe(PROBE_NAMES[1], _setup_retired_replay, False),
        _probe(PROBE_NAMES[2], _setup_witness, False),
        _probe(PROBE_NAMES[3], _setup_watcher, False),
        _probe(PROBE_NAMES[4], _setup_contribution, False),
        _probe(PROBE_NAMES[5], _setup_fresh, True),
        _probe(PROBE_NAMES[6], _setup_expired_handoff, True),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: compare without the freshness planes")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    results = _probes()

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
    print(f"board_drift_plane_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
