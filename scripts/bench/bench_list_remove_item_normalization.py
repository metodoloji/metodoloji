#!/usr/bin/env python3
"""bench_list_remove_item_normalization — does list_remove normalize its item selector like list_add?

    python3 scripts/bench/bench_list_remove_item_normalization.py --samples docs/experiments/E-399/raw/samples.jsonl
    python3 scripts/bench/bench_list_remove_item_normalization.py --broken   # rule-7 control

Probes:
  1. list_add trims a padded item and list_remove with the same padded spelling removes the stored item with one event
  2. list_remove with a padded selector against an absent item returns removed 0, appends no event and leaves updated and snapshot bytes unchanged
  3. list_remove with a whitespace-only selector returns removed 0, appends no event and leaves the list unchanged
  4. the list_remove event stores the trimmed item and replay keeps the trimmed removal identical
  5. removing one of two duplicate items by padded selector removes exactly one occurrence and keeps the other
  6. removed padded selector on a watched list leaves alert routing unchanged while the ack reports the accurate removed count and remaining count
  7. preserved invariant: exact item removal still works, list_remove with an out-of-range index still returns removed 0 without an event, and list_remove by index still removes the indexed item
  8. preserved invariant: removing an existing item from a retired list by a padded selector re-asserts the key, survives snapshot loss via replay and keeps doctor drift in sync

`--broken` restores the pre-fix raw item comparison so padded selectors match no
stored item and whitespace-only selectors filter against an impossible value.

The metric is `list_remove_item_normalization_accuracy`.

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

THRESHOLD = "list_remove_item_normalization_accuracy == 1.0"

PROBE_NAMES = (
    "list_add trims a padded item and list_remove with the same padded spelling removes the stored item with one event",
    "list_remove with a padded selector against an absent item returns removed 0, appends no event and leaves updated and snapshot bytes unchanged",
    "list_remove with a whitespace-only selector returns removed 0, appends no event and leaves the list unchanged",
    "the list_remove event stores the trimmed item and replay keeps the trimmed removal identical",
    "removing one of two duplicate items by padded selector removes exactly one occurrence and keeps the other",
    "removed padded selector on a watched list leaves alert routing unchanged while the ack reports the accurate removed count and remaining count",
    "preserved invariant: exact item removal still works, list_remove with an out-of-range index still returns removed 0 without an event, and list_remove by index still removes the indexed item",
    "preserved invariant: removing an existing item from a retired list by a padded selector re-asserts the key, survives snapshot loss via replay and keeps doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        bb._normalized_list_item = lambda item: str(item)[:bb.MAX_LIST_ITEM_LEN]


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _snap_bytes(root) -> bytes:
    path = pathlib.Path(bb.board_paths(str(root))["snapshot"])
    return path.read_bytes() if path.exists() else b""


def _updated(root) -> float:
    return bb.read_board(str(root))["updated"]


def _values(root, key="l"):
    return bb.read_board(str(root))["keys"][key]["value"]


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="list-remove-item-"))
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


def _padded_item(root):
    bb.list_add(str(root), "l", "  foo  ")


def _single_item(root):
    bb.list_add(str(root), "l", "foo")


def _duplicate_items(root):
    bb.list_add(str(root), "l", "  foo  ")
    bb.list_add(str(root), "l", "foo")


def _three_items(root):
    for it in ("a", "b", "c"):
        bb.list_add(str(root), "l", it)


def _watched_list(root):
    bb.list_add(str(root), "l", "  foo  ")
    bb.subscribe(str(root), "w", "l", channel="notes")


def _retired_list(root):
    bb.list_add(str(root), "l", "  foo  ")
    bb.retire(str(root), "l", reason="superseded")


def _a1(root):
    mark = len(_entries(root))
    ack = bb.list_remove(str(root), "l", item="  foo  ")
    new = _entries(root)[mark:]
    return {"ack": ack, "new": new, "values": _values(root)}


def _a2(root):
    mark = _events(root)
    updated = _updated(root)
    snap = _snap_bytes(root)
    ack = bb.list_remove(str(root), "l", item="  nope  ")
    return {"ack": ack, "delta": _events(root) - mark,
            "updated_same": _updated(root) == updated,
            "snap_same": _snap_bytes(root) == snap,
            "values": _values(root)}


def _a3(root):
    mark = _events(root)
    ack = bb.list_remove(str(root), "l", item="   ")
    return {"ack": ack, "delta": _events(root) - mark,
            "values": _values(root)}


def _a4(root):
    mark = len(_entries(root))
    ack = bb.list_remove(str(root), "l", item="  foo  ")
    new = _entries(root)[mark:]
    bb.rebuild(str(root))
    return {"ack": ack, "new": new, "values": _values(root),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a5(root):
    ack = bb.list_remove(str(root), "l", item="  foo  ")
    return {"ack": ack, "values": _values(root)}


def _a6(root):
    mark = len(_entries(root))
    ack = bb.list_remove(str(root), "l", item=" foo ")
    new = _entries(root)[mark:]
    alerts = bb.pending_alerts(str(root), "notes")
    return {"ack": ack, "new": new, "values": _values(root),
            "alerts": alerts}


def _a7(root):
    a1 = bb.list_remove(str(root), "l", item="b")
    mark = _events(root)
    a2 = bb.list_remove(str(root), "l", index=99)
    d2 = _events(root) - mark
    mark = _events(root)
    a3 = bb.list_remove(str(root), "l", index=0)
    d3 = _events(root) - mark
    return {"a1": a1, "a2": a2, "d2": d2, "a3": a3, "d3": d3,
            "values": _values(root)}


def _a8(root):
    ack = bb.list_remove(str(root), "l", item="  foo  ")
    board = bb.read_board(str(root))
    retired_before = bb.retired_map(str(root))
    bb.rebuild(str(root))
    board_after = bb.read_board(str(root))
    return {"ack": ack, "values": board["keys"]["l"]["value"],
            "retired_before": retired_before,
            "retired_after": bb.retired_map(str(root)),
            "values_after": board_after["keys"]["l"]["value"],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        r["ack"] == {"ok": True, "key": "l", "removed": 1, "count": 0}
        and r["values"] == [] and len(r["new"]) == 1
        and r["new"][0].get("event") == "list_remove"
        and r["new"][0].get("item") == "foo",
        f"ack={r['ack']} new={r['new']} values={r['values']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "key": "l", "removed": 0, "count": 1}
        and r["delta"] == 0 and r["updated_same"] and r["snap_same"]
        and r["values"] == ["foo"],
        f"ack={r['ack']} delta={r['delta']} updated_same={r['updated_same']} snap_same={r['snap_same']} values={r['values']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "key": "l", "removed": 0, "count": 1}
        and r["delta"] == 0 and r["values"] == ["foo"],
        f"ack={r['ack']} delta={r['delta']} values={r['values']}",
    ),
    lambda root, r: (
        r["ack"].get("removed") == 1 and r["values"] == []
        and len(r["new"]) == 1 and r["new"][0].get("item") == "foo"
        and r["drift"] is True,
        f"ack={r['ack']} new={r['new']} values={r['values']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "key": "l", "removed": 1, "count": 1}
        and r["values"] == ["foo"],
        f"ack={r['ack']} values={r['values']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "key": "l", "removed": 1, "count": 0}
        and r["values"] == [] and len(r["new"]) == 1
        and r["new"][0].get("item") == "foo"
        and r["alerts"] == [],
        f"ack={r['ack']} new={r['new']} values={r['values']} alerts={r['alerts']}",
    ),
    lambda root, r: (
        r["a1"].get("removed") == 1 and r["a1"].get("count") == 2
        and r["a2"] == {"ok": True, "key": "l", "removed": 0, "count": 2}
        and r["d2"] == 0 and r["a3"].get("removed") == 1
        and r["a3"].get("count") == 1 and r["d3"] == 1
        and r["values"] == ["c"],
        f"a1={r['a1']} a2={r['a2']} d2={r['d2']} a3={r['a3']} d3={r['d3']} values={r['values']}",
    ),
    lambda root, r: (
        r["ack"].get("removed") == 1 and r["values"] == []
        and r["retired_before"] == {} and r["retired_after"] == {}
        and r["values_after"] == [] and r["drift"] is True,
        f"ack={r['ack']} values={r['values']} retired_before={r['retired_before']} retired_after={r['retired_after']} values_after={r['values_after']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_padded_item, _a1),
    (_single_item, _a2),
    (_single_item, _a3),
    (_padded_item, _a4),
    (_duplicate_items, _a5),
    (_watched_list, _a6),
    (_three_items, _a7),
    (_retired_list, _a8),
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
    print(f"list_remove_item_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
