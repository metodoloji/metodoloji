#!/usr/bin/env python3
"""bench_retired_list_reassert — do list mutations re-assert a retired key?

    python3 scripts/bench/bench_retired_list_reassert.py --samples docs/experiments/E-350/raw/samples.jsonl
    python3 scripts/bench/bench_retired_list_reassert.py --broken   # rule-7 control

Probes:
  1. list-add on a retired key clears its retirement marker and makes the item visible
  2. rebuild from the event log keeps that reassertion
  3. preserved invariant: list-add on an active key still appends
  4. preserved invariant: an untouched retired list key stays retired
  5. list-remove of an existing item on a retired key re-asserts the remaining list
  6. list-clear of a non-empty retired key re-asserts an empty list
  7. preserved invariant: list-remove of an absent item on a retired key leaves it retired

`--broken` disables the reassert helper (the pre-fix fold), so the key stays
hidden while its list content changes.

The metric is `retired_list_reassert_accuracy`.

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

THRESHOLD = "retired_list_reassert_accuracy == 1.0"

PROBE_NAMES = (
    "list-add on a retired key clears its retirement marker and makes the item visible",
    "rebuild from the event log keeps that reassertion",
    "preserved invariant: list-add on an active key still appends",
    "preserved invariant: an untouched retired list key stays retired",
    "list-remove of an existing item on a retired key re-asserts the remaining list",
    "list-clear of a non-empty retired key re-asserts an empty list",
    "preserved invariant: list-remove of an absent item on a retired key leaves it retired",
)

_BROKEN = False


def _root() -> pathlib.Path:
    return pathlib.Path(tempfile.mkdtemp(prefix="retired-list-"))


def _probe(name: str, setup, action, check) -> dict:
    root = _root()
    try:
        setup(root)
        action(root)
        ok, detail = check(root)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _retired_list(root):
    bb.list_add(str(root), "notes", "old")
    bb.retire(str(root), "notes", reason="withdrawn")


def _active_list(root):
    bb.list_add(str(root), "notes", "old")


def _check_list_add_retired(root):
    board = bb.read_board(str(root))
    entry = (board.get("keys") or {}).get("notes") or {}
    retired = "notes" in (board.get("retired") or {})
    ok = entry.get("value") == ["old", "new"] and not retired
    return ok, f"value={entry.get('value')!r} retired={retired}"


def _check_rebuild_retired(root):
    bb.rebuild(str(root))
    board = bb.read_board(str(root))
    entry = (board.get("keys") or {}).get("notes") or {}
    retired = "notes" in (board.get("retired") or {})
    ok = entry.get("value") == ["old", "new"] and not retired
    return ok, f"value={entry.get('value')!r} retired={retired}"


def _check_list_add_active(root):
    board = bb.read_board(str(root))
    entry = (board.get("keys") or {}).get("notes") or {}
    ok = entry.get("value") == ["old", "new"]
    return ok, f"value={entry.get('value')!r}"


def _check_untouched_retired(root):
    board = bb.read_board(str(root))
    retired = "notes" in (board.get("retired") or {})
    return retired, f"retired={retired}"


def _check_list_remove_retired(root):
    board = bb.read_board(str(root))
    entry = (board.get("keys") or {}).get("notes") or {}
    retired = "notes" in (board.get("retired") or {})
    ok = entry.get("value") == [] and not retired
    return ok, f"value={entry.get('value')!r} retired={retired}"


def _check_list_clear_retired(root):
    board = bb.read_board(str(root))
    entry = (board.get("keys") or {}).get("notes") or {}
    retired = "notes" in (board.get("retired") or {})
    ok = entry.get("value") == [] and not retired
    return ok, f"value={entry.get('value')!r} retired={retired}"


def _check_list_remove_absent(root):
    board = bb.read_board(str(root))
    retired = "notes" in (board.get("retired") or {})
    return retired, f"retired={retired}"


def _probes() -> list[dict]:
    add_new = lambda r: bb.list_add(str(r), "notes", "new")  # noqa: E731
    remove_old = lambda r: bb.list_remove(str(r), "notes", item="old")  # noqa: E731
    remove_absent = lambda r: bb.list_remove(str(r), "notes", item="absent")  # noqa: E731
    clear = lambda r: bb.list_clear(str(r), "notes")  # noqa: E731
    noop = lambda r: None  # noqa: E731
    return [
        _probe(PROBE_NAMES[0], _retired_list, add_new, _check_list_add_retired),
        _probe(PROBE_NAMES[1], _retired_list, add_new, _check_rebuild_retired),
        _probe(PROBE_NAMES[2], _active_list, add_new, _check_list_add_active),
        _probe(PROBE_NAMES[3], _retired_list, noop, _check_untouched_retired),
        _probe(PROBE_NAMES[4], _retired_list, remove_old, _check_list_remove_retired),
        _probe(PROBE_NAMES[5], _retired_list, clear, _check_list_clear_retired),
        _probe(PROBE_NAMES[6], _retired_list, remove_absent,
               _check_list_remove_absent),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: disable the list reassert helper")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = fold._reassert_key
    if _BROKEN:
        fold._reassert_key = lambda board, key: None
    try:
        results = _probes()
    finally:
        fold._reassert_key = original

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
    print(f"retired_list_reassert_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
