#!/usr/bin/env python3
"""bench_retired_hot_snapshot_read — does a legacy snapshot keep a retired hot focus?

    python3 scripts/bench/bench_retired_hot_snapshot_read.py --samples docs/experiments/E-334/raw/samples.jsonl
    python3 scripts/bench/bench_retired_hot_snapshot_read.py --broken   # rule-7 control

Probes:
  1. read_board clears a hot key that is in the retired plane
  2. compact_context exposes no hot preview for a retired hot key
  3. doctor focus reports no hot key for a retired hot key
  4. preserved invariant: a live hot key stays hot with its preview
  5. preserved invariant: a retired non-hot key does not clear live hot
  6. preserved invariant: a hot key missing from keys is still cleared

`--broken` wraps the snapshot read so a retired hot key is put back after the
read, reproducing the pre-fix leak.

The metric is `retired_hot_snapshot_accuracy`.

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
from modules import blackboard_diagnostics as diag  # noqa: E402

THRESHOLD = "retired_hot_snapshot_accuracy == 1.0"

PROBE_NAMES = (
    "read_board clears a hot key that is in the retired plane",
    "compact_context exposes no hot preview for a retired hot key",
    "doctor focus reports no hot key for a retired hot key",
    "preserved invariant: a live hot key stays hot with its preview",
    "preserved invariant: a retired non-hot key does not clear live hot",
    "preserved invariant: a hot key missing from keys is still cleared",
)

_BROKEN = False


def _write_snapshot(root: pathlib.Path, *, hot, retired=(), keys=()) -> None:
    board = bb._empty_board()
    now = 1.0
    for key in keys:
        board["keys"][key] = {"value": f"{key} value", "type": "state",
                              "updated": now}
    for key in retired:
        board["retired"][key] = {"reason": "finished", "ts": now}
    board["hot"] = hot
    bb._write_snapshot_atomic(bb.board_paths(str(root)), board)


def _with_read(fn):
    if not _BROKEN:
        return fn()
    original = bb._read_board_unchecked

    def _pre_fix_read(project_root: str) -> dict:
        board = original(project_root)
        snap = bb._read_snapshot(bb.board_paths(project_root))
        hot = snap.get("hot")
        if hot and hot in (snap.get("retired") or {}):
            board["hot"] = hot
        return board

    bb._read_board_unchecked = _pre_fix_read
    try:
        return fn()
    finally:
        bb._read_board_unchecked = original


def _probe(name: str, setup, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-hot-snap-"))
    try:
        setup(root)
        def run():
            return check(root)
        ok, detail = _with_read(run)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    def setup_retired_hot(root):
        _write_snapshot(root, hot="story.1-1", retired=("story.1-1",),
                        keys=("story.1-1",))

    def setup_live_hot(root):
        _write_snapshot(root, hot="story.1-2", keys=("story.1-2",))

    def setup_other_retired(root):
        _write_snapshot(root, hot="story.1-2", retired=("story.1-1",),
                        keys=("story.1-1", "story.1-2"))

    def setup_missing_hot(root):
        _write_snapshot(root, hot="story.gone", keys=("story.1-2",))

    def check_read_clears(root):
        hot = bb.read_board(str(root)).get("hot")
        return hot is None, f"hot={hot!r}"

    def check_compact_hides(root):
        ctx = bb.compact_context(str(root))
        meta = ctx.get("hot_meta")
        return meta is None, f"hot_meta={meta!r}"

    def check_doctor_hides(root):
        doc = diag.doctor(str(root))
        hot = ((doc.get("checks") or {}).get("focus") or {}).get("hot")
        return hot is None, f"doctor_hot={hot!r}"

    def check_live_hot_kept(root):
        board = bb.read_board(str(root))
        meta = bb.compact_context(str(root)).get("hot_meta") or {}
        ok = (board.get("hot") == "story.1-2"
              and meta.get("preview") == "story.1-2 value")
        return ok, f"hot={board.get('hot')!r} meta={meta!r}"

    def check_other_retired_keeps_hot(root):
        hot = bb.read_board(str(root)).get("hot")
        return hot == "story.1-2", f"hot={hot!r}"

    def check_missing_hot_cleared(root):
        hot = bb.read_board(str(root)).get("hot")
        return hot is None, f"hot={hot!r}"

    return [
        _probe(PROBE_NAMES[0], setup_retired_hot, check_read_clears),
        _probe(PROBE_NAMES[1], setup_retired_hot, check_compact_hides),
        _probe(PROBE_NAMES[2], setup_retired_hot, check_doctor_hides),
        _probe(PROBE_NAMES[3], setup_live_hot, check_live_hot_kept),
        _probe(PROBE_NAMES[4], setup_other_retired, check_other_retired_keeps_hot),
        _probe(PROBE_NAMES[5], setup_missing_hot, check_missing_hot_cleared),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: put a retired hot key back after the read")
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
    print(f"retired_hot_snapshot_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
