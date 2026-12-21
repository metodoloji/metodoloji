#!/usr/bin/env python3
"""bench_list_add_text_key_guard — does list_add avoid overwriting a text key?

    python3 scripts/bench/bench_list_add_text_key_guard.py --samples docs/experiments/E-421/raw/samples.jsonl
    python3 scripts/bench/bench_list_add_text_key_guard.py --broken   # rule-7 control

Probes:
  1. list_add on a text key is refused with an error, appends no event and leaves the text value and type unchanged
  2. list_add on a padded text key selector trims the selector, refuses it and emits no event
  3. list_add on a text key on a retired key is refused before mutation, leaves the text value and the retirement marker unchanged and appends no event
  4. list_add still creates a list on an absent key and appends subsequent items with the expected counts
  5. list_add on a cleared empty list works again and reports count 1
  6. list_add on a retired list re-asserts the list and removes the retirement marker as before
  7. preserved invariant: list_clear on a text key still reports cleared 0 and leaves the text untouched, and list_remove on a text key reports removed 0 with no event
  8. preserved invariant: a refused add leaves snapshot and event log untouched across a rebuild, and valid list add and cap trimming replay identically with doctor drift in sync

`--broken` disables the non-list value guard, restoring the pre-fix
list_add that silently converted a text key into a list.

The metric is `list_add_text_key_guard_accuracy`.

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

THRESHOLD = "list_add_text_key_guard_accuracy == 1.0"

PROBE_NAMES = (
    "list_add on a text key is refused with an error, appends no event and leaves the text value and type unchanged",
    "list_add on a padded text key selector trims the selector, refuses it and emits no event",
    "list_add on a text key on a retired key is refused before mutation, leaves the text value and the retirement marker unchanged and appends no event",
    "list_add still creates a list on an absent key and appends subsequent items with the expected counts",
    "list_add on a cleared empty list works again and reports count 1",
    "list_add on a retired list re-asserts the list and removes the retirement marker as before",
    "preserved invariant: list_clear on a text key still reports cleared 0 and leaves the text untouched, and list_remove on a text key reports removed 0 with no event",
    "preserved invariant: a refused add leaves snapshot and event log untouched across a rebuild, and valid list add and cap trimming replay identically with doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        def _legacy_list_add(project_root, key, item):
            key = bb._normalized_arg(key, 200)
            item = bb._normalized_list_item(item)
            if not key:
                return {"ok": False, "error": "empty key"}
            if not item:
                return {"ok": False, "error": "empty item"}
            event = {"event": "list_add", "key": key, "item": item,
                     "ts": bb.time.time()}

            def mut(board):
                paths = bb.board_paths(project_root)
                bb._append_event(paths, event)
                bb._apply_event(board, event)
                bb._clear_hot_if_dangling(board)
                bb._route_alerts(paths, board, event["key"], "update",
                                 f"list '{event['key']}' +1 item (n="
                                 f"{len(board['keys'].get(event['key'], {}).get('value', []))})")
                return board, {"ok": True, "key": event["key"],
                               "count": len(board["keys"].get(event["key"], {}).get("value", []))}

            return bb._mutate(project_root, mut)

        bb.list_add = _legacy_list_add


def _events(root, kind=None) -> list[dict]:
    rows = bb.event_entries(bb.board_paths(str(root)))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def _with_text(root):
    bb.write_key(str(root), "k", "hello", type_="decision")


def _with_retired_text(root):
    _with_text(root)
    bb.retire(str(root), "k", reason="old")


def _with_retired_list(root):
    bb.list_add(str(root), "k", "a")
    bb.retire(str(root), "k", reason="old")


def _with_cleared_list(root):
    bb.list_add(str(root), "k", "a")
    bb.list_clear(str(root), "k")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="list-add-text-"))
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


def _a1(root):
    before = len(_events(root))
    ack = bb.list_add(str(root), "k", "item")
    board = bb.read_board(str(root))
    return {"ack": ack, "entry": board["keys"]["k"],
            "events": _events(root)[before:]}


def _a2(root):
    before = len(_events(root))
    ack = bb.list_add(str(root), " k ", "item")
    board = bb.read_board(str(root))
    return {"ack": ack, "entry": board["keys"]["k"],
            "events": _events(root)[before:]}


def _a3(root):
    before = len(_events(root))
    ack = bb.list_add(str(root), "k", "item")
    board = bb.read_board(str(root))
    return {"ack": ack, "entry": board["keys"]["k"],
            "retired": board["retired"], "events": _events(root)[before:]}


def _a4(root):
    first = bb.list_add(str(root), " fresh ", " one ")
    second = bb.list_add(str(root), "fresh", "two")
    board = bb.read_board(str(root))
    return {"first": first, "second": second, "entry": board["keys"]["fresh"]}


def _a5(root):
    before = len(_events(root))
    ack = bb.list_add(str(root), "k", "b")
    board = bb.read_board(str(root))
    return {"ack": ack, "entry": board["keys"]["k"],
            "events": _events(root)[before:]}


def _a6(root):
    before = len(_events(root))
    ack = bb.list_add(str(root), "k", "b")
    board = bb.read_board(str(root))
    return {"ack": ack, "entry": board["keys"]["k"],
            "retired": board["retired"], "events": _events(root)[before:]}


def _a7(root):
    before = len(_events(root))
    cleared = bb.list_clear(str(root), "k")
    removed = bb.list_remove(str(root), "k", item="hello")
    board = bb.read_board(str(root))
    return {"cleared": cleared, "removed": removed,
            "entry": board["keys"]["k"], "events": _events(root)[before:]}


def _a8(root):
    before = len(_events(root))
    refused = bb.list_add(str(root), "k", "item")
    mid = bb.read_board(str(root))
    mid_events = _events(root)[before:]
    added = bb.list_add(str(root), "L", "one")
    bb.list_add(str(root), "L", "two")
    for i in range(bb.MAX_LIST_ITEMS + 3):
        bb.list_add(str(root), "L", f"x{i:03d}")
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"refused": refused, "mid": mid, "mid_events": mid_events,
            "added": added, "board": board, "rebuilt": rebuilt,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _text_entry(entry):
    return (entry.get("value") == "hello" and entry.get("type") == "decision")


ERROR = {"ok": False, "error": "key 'k' is not a list"}

CHECKS = (
    lambda root, r: (
        r["ack"] == ERROR and _text_entry(r["entry"]) and r["events"] == [],
        f"ack={r['ack']} entry={r['entry']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == ERROR and _text_entry(r["entry"]) and r["events"] == [],
        f"ack={r['ack']} entry={r['entry']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == ERROR and _text_entry(r["entry"])
        and "k" in r["retired"] and r["events"] == [],
        f"ack={r['ack']} entry={r['entry']} retired={r['retired']} "
        f"events={r['events']}",
    ),
    lambda root, r: (
        r["first"] == {"ok": True, "key": "fresh", "count": 1}
        and r["second"] == {"ok": True, "key": "fresh", "count": 2}
        and r["entry"]["value"] == ["one", "two"]
        and r["entry"]["type"] == "list",
        f"first={r['first']} second={r['second']} entry={r['entry']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "key": "k", "count": 1}
        and r["entry"]["value"] == ["b"]
        and [e["event"] for e in r["events"]] == ["list_add"],
        f"ack={r['ack']} entry={r['entry']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "key": "k", "count": 2}
        and r["entry"]["value"] == ["a", "b"]
        and r["retired"] == {}
        and [e["event"] for e in r["events"]] == ["list_add"],
        f"ack={r['ack']} entry={r['entry']} retired={r['retired']} "
        f"events={r['events']}",
    ),
    lambda root, r: (
        r["cleared"] == {"ok": True, "key": "k", "cleared": 0}
        and r["removed"] == {"ok": True, "key": "k", "removed": 0,
                             "count": 0}
        and _text_entry(r["entry"]) and r["events"] == [],
        f"cleared={r['cleared']} removed={r['removed']} entry={r['entry']} "
        f"events={r['events']}",
    ),
    lambda root, r: (
        r["refused"] == ERROR and _text_entry(r["mid"]["keys"]["k"])
        and r["mid_events"] == []
        and r["added"] == {"ok": True, "key": "L", "count": 1}
        and r["board"]["keys"]["L"]["value"] == [
            f"x{i:03d}" for i in range(
                bb.MAX_LIST_ITEMS + 3 - bb.MAX_LIST_ITEMS,
                bb.MAX_LIST_ITEMS + 3)]
        and r["board"]["keys"]["k"]["value"] == "hello"
        and r["rebuilt"]["keys"] == r["board"]["keys"]
        and r["drift"] is True,
        f"refused={r['refused']} mid={r['mid']} mid_events={r['mid_events']} "
        f"added={r['added']} board={r['board']} rebuilt={r['rebuilt']} "
        f"drift={r['drift']}",
    ),
)

ACTIONS = (
    (_with_text, _a1),
    (_with_text, _a2),
    (_with_retired_text, _a3),
    (lambda root: None, _a4),
    (_with_cleared_list, _a5),
    (_with_retired_list, _a6),
    (_with_text, _a7),
    (_with_text, _a8),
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
    print(f"list_add_text_key_guard_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
