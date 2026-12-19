#!/usr/bin/env python3
"""bench_retired_hot_focus — does retiring the hot key clear the live focus?

    python3 scripts/bench/bench_retired_hot_focus.py --samples docs/experiments/E-330/raw/samples.jsonl
    python3 scripts/bench/bench_retired_hot_focus.py --broken   # rule-7 control

Probes:
  1. retiring the hot key clears board["hot"]
  2. compact_context has no hot/hot_meta after the hot key is retired
  3. doctor focus no longer names the retired hot key
  4. rebuilding from the event log keeps the retired hot key cleared
  5. preserved invariant: retiring a non-hot key leaves the hot key intact
  6. preserved invariant: rewriting the retired key with --hot sets focus again

`--broken` wraps the event fold so a retire event leaves the hot key in place,
reproducing the pre-fix rule that retirement did not clear focus.

The metric is `retired_hot_focus_accuracy`.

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

THRESHOLD = "retired_hot_focus_accuracy == 1.0"

PROBE_NAMES = (
    "retiring the hot key clears board hot",
    "compact_context has no hot or hot_meta after the hot key is retired",
    "doctor focus no longer names the retired hot key",
    "rebuilding from the event log keeps the retired hot key cleared",
    "preserved invariant: retiring a non-hot key leaves the hot key intact",
    "preserved invariant: rewriting the retired key with --hot sets focus again",
)

_BROKEN = False


def _with_fold(fn):
    if not _BROKEN:
        return fn()
    original = bb._apply_event

    def _keep_retired_hot(board: dict, ev: dict) -> None:
        was_hot = (ev.get("event") == "retire"
                   and board.get("hot") == ev.get("target"))
        original(board, ev)
        if was_hot:
            board["hot"] = ev.get("target")

    bb._apply_event = _keep_retired_hot
    try:
        return fn()
    finally:
        bb._apply_event = original


def _root() -> pathlib.Path:
    return pathlib.Path(tempfile.mkdtemp(prefix="retired-hot-"))


def _setup_hot(root: pathlib.Path) -> None:
    bb.write_key(str(root), "story.1-1", "in progress", type_="state", hot=True)
    bb.retire(str(root), "story.1-1", reason="done")


def _setup_non_hot_retire(root: pathlib.Path) -> None:
    bb.write_key(str(root), "story.1-1", "in progress", type_="state", hot=True)
    bb.write_key(str(root), "story.1-2", "queued", type_="state")
    bb.retire(str(root), "story.1-2", reason="dropped")


def _setup_rewrite(root: pathlib.Path) -> None:
    _setup_hot(root)
    bb.write_key(str(root), "story.1-1", "restarted", type_="state", hot=True)


def _probe(name: str, setup, check) -> dict:
    root = _root()
    try:
        def run():
            setup(root)
            return check(root)
        ok, detail = _with_fold(run)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    def check_cleared(root):
        hot = bb.read_board(str(root)).get("hot")
        return hot is None, f"hot={hot}"

    def check_compact_cleared(root):
        ctx = bb.compact_context(str(root))
        return (ctx.get("hot") is None and ctx.get("hot_meta") is None,
                f"hot={ctx.get('hot')} hot_meta={ctx.get('hot_meta')}")

    def check_doctor_cleared(root):
        focus = (diag.doctor(str(root)).get("checks") or {}).get("focus") or {}
        return focus.get("hot") is None, f"doctor_focus={focus.get('hot')}"

    def check_rebuild_cleared(root):
        bb.rebuild(str(root))
        hot = bb.read_board(str(root)).get("hot")
        return hot is None, f"hot_after_rebuild={hot}"

    def check_non_hot_keeps_focus(root):
        hot = bb.read_board(str(root)).get("hot")
        return hot == "story.1-1", f"hot={hot}"

    def check_rewrite_sets_focus(root):
        hot = bb.read_board(str(root)).get("hot")
        return hot == "story.1-1", f"hot={hot}"

    return [
        _probe(PROBE_NAMES[0], _setup_hot, check_cleared),
        _probe(PROBE_NAMES[1], _setup_hot, check_compact_cleared),
        _probe(PROBE_NAMES[2], _setup_hot, check_doctor_cleared),
        _probe(PROBE_NAMES[3], _setup_hot, check_rebuild_cleared),
        _probe(PROBE_NAMES[4], _setup_non_hot_retire, check_non_hot_keeps_focus),
        _probe(PROBE_NAMES[5], _setup_rewrite, check_rewrite_sets_focus),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: let a retire event keep the hot key")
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
    print(f"retired_hot_focus_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
