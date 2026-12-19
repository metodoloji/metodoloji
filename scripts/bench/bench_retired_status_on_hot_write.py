#!/usr/bin/env python3
"""bench_retired_status_on_hot_write — does a hot write resurrect a retired status?

    python3 scripts/bench/bench_retired_status_on_hot_write.py --samples docs/experiments/E-333/raw/samples.jsonl
    python3 scripts/bench/bench_retired_status_on_hot_write.py --broken   # rule-7 control

Probes:
  1. a hot write keeps a retired done status retired
  2. a hot write does not resurrect a retired status into focus
  3. a hot write does not rewrite the retired status value
  4. preserved invariant: an active done status still becomes in-progress
  5. preserved invariant: an active in-progress status stays in-progress
  6. preserved invariant: an absent status stays absent

`--broken` reproduces the pre-fix rule: when the hot write sees a retired
done/complete status, it re-writes status as in-progress after the write,
which drops the retirement marker.

The metric is `hot_write_retired_status_accuracy`.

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

THRESHOLD = "hot_write_retired_status_accuracy == 1.0"

PROBE_NAMES = (
    "a hot write keeps a retired done status retired",
    "a hot write does not resurrect a retired status into focus",
    "a hot write does not rewrite the retired status value",
    "preserved invariant: an active done status still becomes in-progress",
    "preserved invariant: an active in-progress status stays in-progress",
    "preserved invariant: an absent status stays absent",
)

_BROKEN = False


def _with_write(fn):
    if not _BROKEN:
        return fn()
    original = bb.write_key

    def _pre_fix_write(project_root: str, key: str, value, *, type_: str = "note",
                       hot: bool = False) -> dict:
        before = bb.read_board(project_root)
        entry = (before.get("keys") or {}).get("status")
        retired_status = "status" in (before.get("retired") or {})
        old = str(entry.get("value", "")).strip().lower() if isinstance(entry, dict) else ""
        ack = original(project_root, key, value, type_=type_, hot=hot)
        if (hot and retired_status and old in ("complete", "done")):
            bb.write_key(project_root, "status", "in-progress", type_="state")
        return ack

    bb.write_key = _pre_fix_write
    try:
        return fn()
    finally:
        bb.write_key = original


def _root() -> pathlib.Path:
    return pathlib.Path(tempfile.mkdtemp(prefix="hot-status-"))


def _setup_retired_done(root: pathlib.Path) -> None:
    bb.write_key(str(root), "status", "done", type_="state")
    bb.retire(str(root), "status", reason="finished")
    bb.write_key(str(root), "story.1-1", "in progress", type_="state", hot=True)


def _setup_active_done(root: pathlib.Path) -> None:
    bb.write_key(str(root), "status", "done", type_="state")
    bb.write_key(str(root), "story.1-1", "in progress", type_="state", hot=True)


def _setup_active_progress(root: pathlib.Path) -> None:
    bb.write_key(str(root), "status", "in-progress", type_="state")
    bb.write_key(str(root), "story.1-1", "in progress", type_="state", hot=True)


def _setup_absent(root: pathlib.Path) -> None:
    bb.write_key(str(root), "story.1-1", "in progress", type_="state", hot=True)


def _probe(name: str, setup, check) -> dict:
    root = _root()
    try:
        def run():
            setup(root)
            return check(root)
        ok, detail = _with_write(run)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    def check_retired_marker(root):
        board = bb.read_board(str(root))
        return "status" in (board.get("retired") or {}), (
            f"retired={'status' in (board.get('retired') or {})}")

    def check_not_in_focus(root):
        focus = bb.compact_context(str(root)).get("focus") or {}
        return "status" not in focus, f"focus={sorted(focus)}"

    def check_value_kept(root):
        value = ((bb.read_board(str(root)).get("keys") or {})
                 .get("status") or {}).get("value")
        return value == "done", f"value={value!r}"

    def check_active_done_corrected(root):
        board = bb.read_board(str(root))
        value = ((board.get("keys") or {}).get("status") or {}).get("value")
        focus = bb.compact_context(str(root)).get("focus") or {}
        ok = value == "in-progress" and focus.get("status") == "in-progress"
        return ok, f"value={value!r} focus_status={focus.get('status')!r}"

    def check_active_progress_kept(root):
        value = ((bb.read_board(str(root)).get("keys") or {})
                 .get("status") or {}).get("value")
        return value == "in-progress", f"value={value!r}"

    def check_absent(root):
        board = bb.read_board(str(root))
        return "status" not in (board.get("keys") or {}), (
            f"status_key={'status' in (board.get('keys') or {})}")

    return [
        _probe(PROBE_NAMES[0], _setup_retired_done, check_retired_marker),
        _probe(PROBE_NAMES[1], _setup_retired_done, check_not_in_focus),
        _probe(PROBE_NAMES[2], _setup_retired_done, check_value_kept),
        _probe(PROBE_NAMES[3], _setup_active_done, check_active_done_corrected),
        _probe(PROBE_NAMES[4], _setup_active_progress, check_active_progress_kept),
        _probe(PROBE_NAMES[5], _setup_absent, check_absent),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: let hot write resurrect a retired status")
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
    print(f"hot_write_retired_status_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
