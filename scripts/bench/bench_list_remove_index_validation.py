#!/usr/bin/env python3
"""bench_list_remove_index_validation — does list_remove validate its index?

    python3 scripts/bench/bench_list_remove_index_validation.py --samples docs/experiments/E-423/raw/samples.jsonl
    python3 scripts/bench/bench_list_remove_index_validation.py --broken   # rule-7 control

Probes:
  1. list_remove with a non-numeric index string is refused with an error, appends no event and leaves the list unchanged instead of raising
  2. list_remove with a list, None-blocking struct or other non-integer index type is refused with no event and leaves the list unchanged
  3. list_remove with a float or boolean index is refused with no event and leaves the list unchanged
  4. list_remove with a padded integer-string index trims and converts it to int, removes the indexed item and records an int index in the event
  5. negative integer and integer-string indices still address items from the end as before
  6. missing or blank index with no item is refused with the selector error and appends no event
  7. out-of-range indices and absent items remain no-op successes with removed 0 and no event, and removing from a retired list re-asserts it as before
  8. preserved invariant: item selector removal, refusal leaving snapshot and event log untouched across a rebuild, and valid removals replay identically with doctor drift in sync

`--broken` restores the pre-fix int(index) coercion, which raises on
non-numeric strings and silently truncates floats and booleans.

The metric is `list_remove_index_validation_accuracy`.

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

THRESHOLD = "list_remove_index_validation_accuracy == 1.0"

PROBE_NAMES = (
    "list_remove with a non-numeric index string is refused with an error, appends no event and leaves the list unchanged instead of raising",
    "list_remove with a list, None-blocking struct or other non-integer index type is refused with no event and leaves the list unchanged",
    "list_remove with a float or boolean index is refused with no event and leaves the list unchanged",
    "list_remove with a padded integer-string index trims and converts it to int, removes the indexed item and records an int index in the event",
    "negative integer and integer-string indices still address items from the end as before",
    "missing or blank index with no item is refused with the selector error and appends no event",
    "out-of-range indices and absent items remain no-op successes with removed 0 and no event, and removing from a retired list re-asserts it as before",
    "preserved invariant: item selector removal, refusal leaving snapshot and event log untouched across a rebuild, and valid removals replay identically with doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        def _legacy_list_remove(project_root, key, *, item=None, index=None):
            key = bb._normalized_arg(key, 200)
            if not key:
                return {"ok": False, "error": "empty key"}
            event = {"event": "list_remove", "key": key, "ts": bb.time.time()}
            if item is not None:
                event["item"] = bb._normalized_list_item(item)
            elif index is not None:
                event["index"] = int(index)
            else:
                return {"ok": False,
                        "error": "list-remove needs --item or --index"}

            def mut(board):
                entry = board["keys"].get(event["key"])
                values = (entry.get("value")
                          if entry and isinstance(entry.get("value"), list)
                          else None)
                before = len(values) if values is not None else 0
                changed = False
                if values is not None:
                    if event.get("index") is not None:
                        try:
                            idx = int(event["index"])
                            changed = -before <= idx < before
                        except (TypeError, ValueError):
                            changed = False
                    elif event.get("item") is not None:
                        changed = str(event["item"]) in values
                if not changed and bb._noop_event_guard():
                    return board, {"ok": True, "key": event["key"],
                                   "removed": 0, "count": before}
                bb._append_event(bb.board_paths(project_root), event)
                bb._apply_event(board, event)
                entry = board["keys"].get(event["key"])
                after = (len(entry["value"])
                         if entry and isinstance(entry.get("value"), list)
                         else 0)
                return board, {"ok": True, "key": event["key"],
                               "removed": before - after, "count": after}

            return bb._mutate(project_root, mut)

        bb.list_remove = _legacy_list_remove


def _events(root, kind=None) -> list[dict]:
    rows = bb.event_entries(bb.board_paths(str(root)))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def _with_list(root):
    for it in ("a", "b", "c"):
        bb.list_add(str(root), "l", it)


def _with_retired_list(root):
    _with_list(root)
    bb.retire(str(root), "l", reason="old")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="list-remove-index-"))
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


def _values(root):
    return bb.read_board(str(root))["keys"]["l"]["value"]


def _a1(root):
    before = len(_events(root))
    ack = bb.list_remove(str(root), "l", index="abc")
    return {"ack": ack, "values": _values(root),
            "events": _events(root)[before:]}


def _a2(root):
    before = len(_events(root))
    acks = [bb.list_remove(str(root), "l", index=[1]),
            bb.list_remove(str(root), "l", index={"n": 1})]
    return {"acks": acks, "values": _values(root),
            "events": _events(root)[before:]}


def _a3(root):
    before = len(_events(root))
    acks = [bb.list_remove(str(root), "l", index=1.5),
            bb.list_remove(str(root), "l", index=True),
            bb.list_remove(str(root), "l", index=False)]
    return {"acks": acks, "values": _values(root),
            "events": _events(root)[before:]}


def _a4(root):
    before = len(_events(root))
    ack = bb.list_remove(str(root), "l", index=" 1 ")
    return {"ack": ack, "values": _values(root),
            "events": _events(root)[before:]}


def _a5(root):
    first = bb.list_remove(str(root), "l", index=-1)
    second = bb.list_remove(str(root), "l", index=" -1 ")
    return {"first": first, "second": second, "values": _values(root)}


def _a6(root):
    before = len(_events(root))
    acks = [bb.list_remove(str(root), "l"),
            bb.list_remove(str(root), "l", index="   ")]
    return {"acks": acks, "values": _values(root),
            "events": _events(root)[before:]}


def _a7(root):
    before = len(_events(root))
    out_of_range = bb.list_remove(str(root), "l", index=99)
    absent = bb.list_remove(str(root), "l", item="zz")
    events_noop = _events(root)[before:]
    retired = bb.retire(str(root), "l", reason="old")
    removed = bb.list_remove(str(root), "l", index=" 0 ")
    return {"out": out_of_range, "absent": absent,
            "events_noop": events_noop, "retired": retired,
            "removed": removed, "values": _values(root),
            "still_retired": "l" in bb.read_board(str(root))["retired"]}


def _a8(root):
    before = len(_events(root))
    refused = bb.list_remove(str(root), "l", index="abc")
    mid = _values(root)
    mid_events = _events(root)[before:]
    by_item = bb.list_remove(str(root), " l ", item=" b ")
    by_index = bb.list_remove(str(root), "l", index=" 0 ")
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"refused": refused, "mid": mid, "mid_events": mid_events,
            "by_item": by_item, "by_index": by_index,
            "board": board, "rebuilt": rebuilt,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


INDEX_ERROR = {"ok": False, "error": "list-remove needs an integer --index"}
SELECTOR_ERROR = {"ok": False, "error": "list-remove needs --item or --index"}

CHECKS = (
    lambda root, r: (
        r["ack"] == INDEX_ERROR and r["values"] == ["a", "b", "c"]
        and r["events"] == [],
        f"ack={r['ack']} values={r['values']} events={r['events']}",
    ),
    lambda root, r: (
        r["acks"] == [INDEX_ERROR, INDEX_ERROR]
        and r["values"] == ["a", "b", "c"] and r["events"] == [],
        f"acks={r['acks']} values={r['values']} events={r['events']}",
    ),
    lambda root, r: (
        r["acks"] == [INDEX_ERROR, INDEX_ERROR, INDEX_ERROR]
        and r["values"] == ["a", "b", "c"] and r["events"] == [],
        f"acks={r['acks']} values={r['values']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "key": "l", "removed": 1, "count": 2}
        and r["values"] == ["a", "c"]
        and len(r["events"]) == 1
        and r["events"][0]["index"] == 1
        and isinstance(r["events"][0]["index"], int),
        f"ack={r['ack']} values={r['values']} events={r['events']}",
    ),
    lambda root, r: (
        r["first"] == {"ok": True, "key": "l", "removed": 1, "count": 2}
        and r["second"] == {"ok": True, "key": "l", "removed": 1, "count": 1}
        and r["values"] == ["a"],
        f"first={r['first']} second={r['second']} values={r['values']}",
    ),
    lambda root, r: (
        r["acks"] == [SELECTOR_ERROR, SELECTOR_ERROR]
        and r["values"] == ["a", "b", "c"] and r["events"] == [],
        f"acks={r['acks']} values={r['values']} events={r['events']}",
    ),
    lambda root, r: (
        r["out"] == {"ok": True, "key": "l", "removed": 0, "count": 3}
        and r["absent"] == {"ok": True, "key": "l", "removed": 0, "count": 3}
        and r["events_noop"] == []
        and r["retired"].get("ok") is True
        and r["removed"] == {"ok": True, "key": "l", "removed": 1, "count": 2}
        and r["values"] == ["b", "c"] and r["still_retired"] is False,
        f"out={r['out']} absent={r['absent']} events_noop={r['events_noop']} "
        f"retired={r['retired']} removed={r['removed']} values={r['values']} "
        f"still_retired={r['still_retired']}",
    ),
    lambda root, r: (
        r["refused"] == INDEX_ERROR and r["mid"] == ["a", "b", "c"]
        and r["mid_events"] == []
        and r["by_item"] == {"ok": True, "key": "l", "removed": 1,
                             "count": 2}
        and r["by_index"] == {"ok": True, "key": "l", "removed": 1,
                              "count": 1}
        and r["board"]["keys"]["l"]["value"] == ["c"]
        and r["rebuilt"]["keys"] == r["board"]["keys"]
        and r["drift"] is True,
        f"refused={r['refused']} mid={r['mid']} mid_events={r['mid_events']} "
        f"by_item={r['by_item']} by_index={r['by_index']} "
        f"board={r['board']} rebuilt={r['rebuilt']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_with_list, _a1),
    (_with_list, _a2),
    (_with_list, _a3),
    (_with_list, _a4),
    (_with_list, _a5),
    (_with_list, _a6),
    (_with_retired_list, _a7),
    (_with_list, _a8),
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    records = []
    for name, (setup, action), check in zip(PROBE_NAMES, ACTIONS, CHECKS):
        records.append(_probe(name, setup, action, check))
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"list_remove_index_validation_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
