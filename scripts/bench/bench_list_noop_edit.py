#!/usr/bin/env python3
"""bench_list_noop_edit — do no-op list edits refresh key updated?

    python3 scripts/bench/bench_list_noop_edit.py --samples docs/experiments/E-374/raw/samples.jsonl
    python3 scripts/bench/bench_list_noop_edit.py --broken   # rule-7 control

Probes:
  1. no-op list_remove by an absent item does not refresh key updated
  2. no-op list_remove by an out-of-range index does not refresh key updated
  3. no-op list_clear on an empty list does not refresh key updated
  4. no-op list_remove on a retired list keeps it retired and does not refresh updated
  5. rebuild from the event log after no-op list edits preserves the original updated timestamps
  6. preserved invariant: real list_add, list_remove and list_clear refresh updated and change the list
  7. preserved invariant: real list_clear on a retired list reasserts the key
  8. preserved invariant: real list_add still routes one update alert to the watching subscriber

`--broken` restores the pre-fix fold refresh (updated stamped on every
list_remove and list_clear, even when the list did not change).

The metric is `list_noop_edit_accuracy`.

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

THRESHOLD = "list_noop_edit_accuracy == 1.0"

PROBE_NAMES = (
    "no-op list_remove by an absent item does not refresh key updated",
    "no-op list_remove by an out-of-range index does not refresh key updated",
    "no-op list_clear on an empty list does not refresh key updated",
    "no-op list_remove on a retired list keeps it retired and does not refresh updated",
    "rebuild from the event log after no-op list edits preserves the original updated timestamps",
    "preserved invariant: real list_add, list_remove and list_clear refresh updated and change the list",
    "preserved invariant: real list_clear on a retired list reasserts the key",
    "preserved invariant: real list_add still routes one update alert to the watching subscriber",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="list-noop-edit-"))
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


def _with_item(root):
    bb.list_add(str(root), "l", "i1")


def _empty_list(root):
    bb.list_add(str(root), "l", "i1")
    bb.list_remove(str(root), "l", item="i1")


def _retired_list(root):
    bb.list_add(str(root), "l", "i1")
    bb.retire(str(root), "l", reason="done")


def _watched_list(root):
    bb.list_add(str(root), "l", "i1")
    bb.subscribe(str(root), "w", "l", channel="notes")


def _updated(root, key="l"):
    return bb.read_board(str(root))["keys"][key]["updated"]


def _value(root, key="l"):
    return bb.read_board(str(root))["keys"][key]["value"]


def _noop_remove_item(root):
    time.sleep(0.01)
    before = _updated(root)
    bb.list_remove(str(root), "l", item="nope")
    return before


def _noop_remove_index(root):
    time.sleep(0.01)
    before = _updated(root)
    bb.list_remove(str(root), "l", index=99)
    return before


def _noop_clear_empty(root):
    time.sleep(0.01)
    before = _updated(root)
    bb.list_clear(str(root), "l")
    return before


def _retired_noop_remove(root):
    time.sleep(0.01)
    before = _updated(root)
    bb.list_remove(str(root), "l", item="nope")
    return before


def _noop_edits_then_rebuild(root):
    time.sleep(0.01)
    before = _updated(root)
    bb.list_remove(str(root), "l", item="nope")
    bb.list_remove(str(root), "l", index=99)
    bb.rebuild(str(root))
    return before


def _real_edits(root):
    time.sleep(0.01)
    t0 = _updated(root)
    bb.list_add(str(root), "l", "i2")
    t1 = _updated(root)
    bb.list_remove(str(root), "l", index=0)
    t2 = _updated(root)
    values_after_remove = _value(root)
    time.sleep(0.01)
    bb.list_clear(str(root), "l")
    t3 = _updated(root)
    values_after_clear = _value(root)
    return (t0, t1, t2, t3, values_after_remove, values_after_clear)


def _real_clear_retired(root):
    time.sleep(0.01)
    bb.list_clear(str(root), "l")


def _real_add_watched(root):
    time.sleep(0.01)
    bb.list_add(str(root), "l", "i2")


def _list_alerts(root):
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("channel") == "notes" and a.get("kind") == "update"]


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _with_item, _noop_remove_item,
               lambda r, before: (_updated(r) == before,
                                  f"updated {'changed' if _updated(r) != before else 'kept'}")),
        _probe(PROBE_NAMES[1], _with_item, _noop_remove_index,
               lambda r, before: (_updated(r) == before,
                                  f"updated {'changed' if _updated(r) != before else 'kept'}")),
        _probe(PROBE_NAMES[2], _empty_list, _noop_clear_empty,
               lambda r, before: (_updated(r) == before,
                                  f"updated {'changed' if _updated(r) != before else 'kept'}")),
        _probe(PROBE_NAMES[3], _retired_list, _retired_noop_remove,
               lambda r, before: ("l" in bb.retired_map(str(r))
                                  and _updated(r) == before,
                                  f"retired={'l' in bb.retired_map(str(r))} "
                                  f"updated {'changed' if _updated(r) != before else 'kept'}")),
        _probe(PROBE_NAMES[4], _with_item, _noop_edits_then_rebuild,
               lambda r, before: (_updated(r) == before,
                                  f"rebuilt updated {'changed' if _updated(r) != before else 'kept'}")),
        _probe(PROBE_NAMES[5], _with_item, _real_edits,
               lambda r, res: (res[1] > res[0] and res[2] > res[1]
                               and res[3] > res[2]
                               and res[4] == ["i2"]
                               and res[5] == [],
                               f"timestamps advanced, {res[4]} -> {res[5]}")),
        _probe(PROBE_NAMES[6], _retired_list, _real_clear_retired,
               lambda r, _res: ("l" not in bb.retired_map(str(r))
                                and _value(r) == [],
                                f"retired={'l' in bb.retired_map(str(r))} value={_value(r)!r}")),
        _probe(PROBE_NAMES[7], _watched_list, _real_add_watched,
               lambda r, _res: (len(_list_alerts(r)) == 1,
                                f"update alerts={len(_list_alerts(r))}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: no-op list edits refresh updated")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_apply = bb._apply_event
    if _BROKEN:
        def _pre_fix_apply(board, ev):
            original_apply(board, ev)
            kind = ev.get("event")
            if kind in ("list_remove", "list_clear"):
                entry = board.get("keys", {}).get(str(ev.get("key", ""))[:200])
                if entry and isinstance(entry.get("value"), list):
                    entry["updated"] = ev.get("ts", 0.0)

        bb._apply_event = _pre_fix_apply
    try:
        results = _probes()
    finally:
        bb._apply_event = original_apply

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
    print(f"list_noop_edit_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
