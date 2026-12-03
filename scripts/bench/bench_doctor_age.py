#!/usr/bin/env python3
"""A rebuild must date the board it writes, not leave it at the epoch.

    python3 scripts/bench/bench_doctor_age.py --samples docs/experiments/E-238/raw/samples.jsonl
    python3 scripts/bench/bench_doctor_age.py --broken   # rule-7 control

`doctor` names `blackboard.py rebuild` as THE remedy for a drifted board. Run
on the live plugin board, the remedy worked (drift cleared) and then the same
doctor reported `snapshot v4, 20790d old`: `_replay_events` folds into
`_empty_board()`, whose `updated` is 0.0, and no folded event sets it — only a
mutation does. So every board repaired the documented way claims to be from
1970, and the one surface whose job is to tell an operator whether the board is
fresh states the opposite of the truth (a 57-year-old snapshot that is
milliseconds old).

The probes drive the shipped `rebuild`/`read_board`/`doctor` on throwaway
projects in both backends. The backdated probe writes events with known `ts`
values, so "the board is dated by its newest event" is compared against the
truth rather than against wall-clock slop.

`--broken` restores the pre-fix replay (no `updated` stamp): the fresh-board
probes, the backdated probe and the rendered age fail while the empty-board
refusal still passes. The control fails for the reason this record names, not
for a crash.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
BROKEN = False
_THRESHOLD = "snapshot_age_accuracy == 1.0"

sys.path.insert(0, str(ROOT / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402

_ORIGINAL_REPLAY = bb._replay_events


def _use_json() -> None:
    os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"


def _use_sqlite() -> None:
    os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "sqlite"


def _backdated_events(td: str, ages: tuple[int, ...]) -> float:
    """Write one `write` event per age (seconds before now); return newest ts."""
    paths = bb.board_paths(td)
    events = pathlib.Path(paths["events"])
    events.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    stamps = [now - age for age in ages]
    with events.open("w", encoding="utf-8") as fh:
        for i, ts in enumerate(stamps):
            fh.write(json.dumps({"event": "write", "key": f"probe.{i}",
                                 "value": str(i), "type": "note", "ts": ts}) + "\n")
    return max(stamps)


def _fresh_board_probe() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        bb.write_key(td, "probe.key", "1")
        rebuilt = bb.rebuild(td)
        board = bb.read_board(td)
        updated = float(board.get("updated") or 0.0)
        age = time.time() - updated
        ok = bool(rebuilt.get("ok")) and 0 <= age < 60
        return ok, f"rebuilt={rebuilt.get('ok')} snapshot_age_s={age:.0f}"


def _probe_json_fresh() -> tuple[bool, str]:
    _use_json()
    return _fresh_board_probe()


def _probe_sqlite_fresh() -> tuple[bool, str]:
    _use_sqlite()
    return _fresh_board_probe()


def _probe_backdated_dates_the_board() -> tuple[bool, str]:
    _use_json()
    with tempfile.TemporaryDirectory() as td:
        newest = _backdated_events(td, (7200, 3600))
        rebuilt = bb.rebuild(td)
        board = bb.read_board(td)
        updated = float(board.get("updated") or 0.0)
        ok = bool(rebuilt.get("ok")) and abs(updated - newest) < 1.0
        return ok, f"updated={updated:.0f} newest_event={newest:.0f}"


def _probe_doctor_renders_a_true_age() -> tuple[bool, str]:
    _use_json()
    with tempfile.TemporaryDirectory() as td:
        _backdated_events(td, (7200, 3600))
        bb.rebuild(td)
        age = bb.doctor(td)["checks"]["snapshot"]["age"]
        # One hour old: the rendering must say so, not invent days.
        ok = age == "1h"
        return ok, f"rendered_age={age!r}"


def _probe_empty_board_refused() -> tuple[bool, str]:
    _use_json()
    with tempfile.TemporaryDirectory() as td:
        rebuilt = bb.rebuild(td)
        ok = rebuilt.get("ok") is False and "no board" in str(rebuilt.get("error", ""))
        return ok, f"rebuild={rebuilt}"


PROBES = [
    ("json fresh board is dated by the rebuild", _probe_json_fresh),
    ("sqlite fresh board is dated by the rebuild", _probe_sqlite_fresh),
    ("backdated log dates the board by its newest event",
     _probe_backdated_dates_the_board),
    ("doctor renders that age instead of decades", _probe_doctor_renders_a_true_age),
    ("an absent board is refused, not created", _probe_empty_board_refused),
]


def run() -> list[dict]:
    if BROKEN:
        # Pre-fix replay: the fold never stamps `updated` (0.0 after a rebuild).
        def _undated(paths):
            board = _ORIGINAL_REPLAY(paths)
            board["updated"] = 0.0
            return board

        bb._replay_events = _undated
    else:
        bb._replay_events = _ORIGINAL_REPLAY
    results = []
    try:
        for name, probe in PROBES:
            try:
                ok, detail = probe()
            except Exception as exc:  # a crashed probe is a failed probe
                ok, detail = False, f"crashed: {exc}"
            results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                            "impl": "product"})
    finally:
        bb._replay_events = _ORIGINAL_REPLAY
        os.environ.pop("METODOLOJI_BLACKBOARD_BACKEND", None)
    return results


def main(argv=None) -> int:
    global BROKEN
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write one JSON object per probe to this path")
    args = ap.parse_args(argv)
    BROKEN = args.broken

    results = run()
    if args.samples:
        path = pathlib.Path(args.samples)
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for r in results:
                fh.write(json.dumps({"probe": r["probe"], "ok": r["ok"],
                                     "impl": r["impl"]}) + "\n")

    passed = sum(1 for r in results if r["ok"])
    total = len(results)
    for r in results:
        print(f"[{'ok' if r['ok'] else 'FAIL'}] {r['probe']}: {r['detail']}")
    print(f"snapshot_age_accuracy={passed / total:.2f} ({passed}/{total})")
    # The printed number is the verdict; the control must report a low score.
    return 0


if __name__ == "__main__":
    sys.exit(main())
