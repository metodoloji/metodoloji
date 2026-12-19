#!/usr/bin/env python3
"""bench_retired_direction_doctor — does doctor ignore a retired direction?

    python3 scripts/bench/bench_retired_direction_doctor.py --samples docs/experiments/E-326/raw/samples.jsonl
    python3 scripts/bench/bench_retired_direction_doctor.py --broken   # rule-7 control

Probes:
  1. a retired direction is not reported present
  2. a retired direction produces no stale warning
  3. a retired direction produces no drift warning beside a hot run
  4. preserved invariant: an active stale direction still reports present and warns
  5. preserved invariant: an active direction linked to the hot run clears drift
  6. preserved invariant: rewriting a retired direction reasserts it and checks run again

`--broken` wraps read_board so the retired plane is ignored, reproducing the
pre-fix doctor rule that read the key without asking whether it was retired.

The metric is `retired_direction_doctor_accuracy`.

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

# Frozen fixtures read blackboard.json directly by hand, like E-117.
os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402

THRESHOLD = "retired_direction_doctor_accuracy == 1.0"
BASE_CLOCK = 1_800_000_000.0
STALE_AGE = 31 * 86400.0

PROBE_NAMES = (
    "a retired direction is not reported present",
    "a retired direction produces no stale warning",
    "a retired direction produces no drift warning beside a hot run",
    "preserved invariant: an active stale direction still reports present and warns",
    "preserved invariant: an active direction linked to the hot run clears drift",
    "preserved invariant: rewriting a retired direction reasserts it and checks run again",
)

_BROKEN = False
_REAL_TIME = time.time


class _Clock:
    def __init__(self) -> None:
        self.now = BASE_CLOCK

    def __enter__(self):
        time.time = lambda: self.now
        return self

    def __exit__(self, *exc):
        time.time = _REAL_TIME


def _doctor(root: str) -> dict:
    if _BROKEN:
        original = bb.read_board

        def _old_read_board(project_root: str) -> dict:
            board = original(project_root)
            board = dict(board)
            board["retired"] = {}
            return board

        bb.read_board = _old_read_board
        try:
            return diag.doctor(root)
        finally:
            bb.read_board = original
    return diag.doctor(root)


def _fixture_retired(root: str, clock: _Clock) -> None:
    bb.write_key(root, "direction", "ship memory", type_="direction")
    clock.now = BASE_CLOCK + STALE_AGE
    bb.write_key(root, "story.1-1", "in progress", type_="state", hot=True)
    bb.retire(root, "direction", "superseded")


def _fixture_active_stale(root: str, clock: _Clock) -> None:
    bb.write_key(root, "direction", "ship memory", type_="direction")
    clock.now = BASE_CLOCK + STALE_AGE
    bb.write_key(root, "story.1-1", "in progress", type_="state", hot=True)


def _fixture_active_linked(root: str, clock: _Clock) -> None:
    _fixture_active_stale(root, clock)
    bb.link(root, "story.1-1", "direction", relation="informs")


def _fixture_rewritten(root: str, clock: _Clock) -> None:
    bb.write_key(root, "direction", "ship memory", type_="direction")
    bb.retire(root, "direction", "paused")
    bb.write_key(root, "direction", "ship memory again", type_="direction")
    clock.now = BASE_CLOCK + STALE_AGE
    bb.write_key(root, "story.1-1", "in progress", type_="state", hot=True)


def _probe(name: str, setup, check) -> dict:
    root = tempfile.mkdtemp(prefix="retired-direction-")
    try:
        with _Clock() as clock:
            setup(root, clock)
            doc = _doctor(root)
        ok, detail = check(doc)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _direction_warnings(doc: dict) -> list:
    warnings = list(doc.get("warnings") or [])
    warnings.extend(doc.get("signal_warnings") or [])
    return [w for w in warnings if "direction" in str(w)]


def _probes() -> list[dict]:
    def check_not_present(doc):
        info = doc["checks"]["direction"]
        ok = info["present"] is False and info["status"] == "ok"
        return ok, f"present={info['present']} status={info['status']}"

    def check_no_stale(doc):
        stale = [w for w in doc.get("warnings") or []
                 if "direction set but not updated" in w]
        return not stale, f"stale_warnings={stale}"

    def check_no_drift(doc):
        drift = [w for w in doc.get("signal_warnings") or []
                 if "direction drift" in w]
        return not drift, f"drift_warnings={drift}"

    def check_active_stale(doc):
        info = doc["checks"]["direction"]
        stale = [w for w in doc.get("warnings") or []
                 if "direction set but not updated" in w]
        ok = info["present"] is True and info["status"] == "warn" and bool(stale)
        return ok, f"present={info['present']} status={info['status']} stale={bool(stale)}"

    def check_linked(doc):
        info = doc["checks"]["direction"]
        drift = [w for w in doc.get("signal_warnings") or []
                 if "direction drift" in w]
        ok = info["linked_to_hot"] is True and not drift
        return ok, f"linked_to_hot={info['linked_to_hot']} drift={bool(drift)}"

    def check_rewritten(doc):
        info = doc["checks"]["direction"]
        stale = [w for w in doc.get("warnings") or []
                 if "direction set but not updated" in w]
        ok = info["present"] is True and bool(stale)
        return ok, f"present={info['present']} stale={bool(stale)}"

    return [
        _probe(PROBE_NAMES[0], _fixture_retired, check_not_present),
        _probe(PROBE_NAMES[1], _fixture_retired, check_no_stale),
        _probe(PROBE_NAMES[2], _fixture_retired, check_no_drift),
        _probe(PROBE_NAMES[3], _fixture_active_stale, check_active_stale),
        _probe(PROBE_NAMES[4], _fixture_active_linked, check_linked),
        _probe(PROBE_NAMES[5], _fixture_rewritten, check_rewritten),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: ignore the retired plane (pre-fix rule)")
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
    print(f"retired_direction_doctor_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
