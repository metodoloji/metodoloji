#!/usr/bin/env python3
"""bench_tool_stamp_blank_target — does stamp_tool_event ignore a blank target?

    python3 scripts/bench/bench_tool_stamp_blank_target.py --samples docs/experiments/E-425/raw/samples.jsonl
    python3 scripts/bench/bench_tool_stamp_blank_target.py --broken   # rule-7 control

Probes:
  1. stamp_tool_event with an empty target returns ok true touched 0 and appends no event or last_tool key
  2. stamp_tool_event with a whitespace-only target returns ok true touched 0 and appends no event or last_tool key
  3. stamp_tool_event with a None target returns ok true touched 0 and appends no event or last_tool key
  4. stamp_tool_event with a blank target on a board with a watched canvas appends no event, stamps no key, lands no auto cell and routes no alert
  5. stamp_tool_event with a blank target and only-if-watched enabled stays a no-op without an event or last_tool key
  6. stamp_tool_event with a nonblank padded or overlong target still trims, caps and stamps the target and tool event
  7. preserved invariant: a real direct stamp appends one tool event and stamps last_tool, and a real watched touch lands the auto cell plus tool and canvas_touch events, lists the canvas touched and keeps its hook phase across rebuild with doctor drift in sync
  8. preserved invariant: a blank target after a valid stamp leaves the prior last_tool value and event log untouched, while the next nonblank stamp still overwrites it

`--broken` restores the pre-fix guard that only skips a blank tool name, so a
blank target still appends a tool event and clobbers last_tool.<tool>.

The metric is `tool_stamp_blank_target_accuracy`.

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

THRESHOLD = "tool_stamp_blank_target_accuracy == 1.0"

PROBE_NAMES = (
    "stamp_tool_event with an empty target returns ok true touched 0 and appends no event or last_tool key",
    "stamp_tool_event with a whitespace-only target returns ok true touched 0 and appends no event or last_tool key",
    "stamp_tool_event with a None target returns ok true touched 0 and appends no event or last_tool key",
    "stamp_tool_event with a blank target on a board with a watched canvas appends no event, stamps no key, lands no auto cell and routes no alert",
    "stamp_tool_event with a blank target and only-if-watched enabled stays a no-op without an event or last_tool key",
    "stamp_tool_event with a nonblank padded or overlong target still trims, caps and stamps the target and tool event",
    "preserved invariant: a real direct stamp appends one tool event and stamps last_tool, and a real watched touch lands the auto cell plus tool and canvas_touch events, lists the canvas touched and keeps its hook phase across rebuild with doctor drift in sync",
    "preserved invariant: a blank target after a valid stamp leaves the prior last_tool value and event log untouched, while the next nonblank stamp still overwrites it",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        bb._blank_tool_stamp = lambda tool_name, target: not tool_name


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="tool-stamp-blank-target-"))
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


def _empty(root):
    pass


def _watched(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_watch(str(root), "c", "docs/")
    bb.subscribe(str(root), "w", "c", channel="notes")


def _with_stamp(root):
    bb.stamp_tool_event(str(root), "Edit", "docs/original.md")


def _blank_case(target):
    def action(root):
        mark = len(_entries(root))
        ack = bb.stamp_tool_event(str(root), "Edit", target)
        board = bb.read_board(str(root))
        return {"ack": ack, "new": _entries(root)[mark:],
                "keys": list(board["keys"])}
    return action


def _a4(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "Edit", "   ")
    board = bb.read_board(str(root))
    notes = [a for a in board["alerts"] if a.get("channel") == "notes"]
    return {"ack": ack, "new": _entries(root)[mark:],
            "keys": list(board["keys"]),
            "cells": board["canvases"]["c"]["cells"],
            "alerts": notes}


def _a5(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "Edit", "   ", _only_if_watched=True)
    board = bb.read_board(str(root))
    return {"ack": ack, "new": _entries(root)[mark:],
            "keys": list(board["keys"]),
            "cells": board["canvases"]["c"]["cells"]}


def _a6(root):
    mark = len(_entries(root))
    padded = bb.stamp_tool_event(str(root), "Edit", "  docs/padded.md  ")
    padded_new = _entries(root)[mark:]
    padded_stamp = bb.read_board(str(root))["keys"].get("last_tool.Edit")
    mark2 = len(_entries(root))
    overlong = bb.stamp_tool_event(str(root), "Edit", "src/" + "a" * 350)
    overlong_new = _entries(root)[mark2:]
    board = bb.read_board(str(root))
    cap = bb.MAX_WATCH_PATH_LEN
    return {"padded": padded, "padded_new": padded_new,
            "overlong": overlong, "overlong_new": overlong_new,
            "cap": cap,
            "padded_stamp": padded_stamp,
            "overlong_stamp": board["keys"].get("last_tool.Edit"),
            "padded_events": [e for e in padded_new if e.get("event") == "tool"],
            "overlong_events": [e for e in overlong_new
                                if e.get("event") == "tool"]}


def _a7(root):
    direct_mark = len(_entries(root))
    direct = bb.stamp_tool_event(str(root), "bash", "anything.txt")
    direct_new = _entries(root)[direct_mark:]
    before = bb.read_board(str(root))
    touch_mark = len(_entries(root))
    touch = bb.stamp_tool_event(str(root), "Edit", "docs/a.md",
                                hook_event="PostToolUse",
                                _only_if_watched=True)
    touch_new = _entries(root)[touch_mark:]
    after = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"direct": direct, "direct_new": direct_new,
            "direct_stamp": before["keys"].get("last_tool.bash"),
            "touch": touch, "touch_new": touch_new,
            "cell": after["canvases"]["c"]["cells"].get("docs/a.md"),
            "touch_stamp": after["keys"].get("last_tool.Edit"),
            "rebuilt_stamp": rebuilt["keys"].get("last_tool.Edit"),
            "rebuilt_cells": rebuilt["canvases"]["c"]["cells"],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a8(root):
    mark = len(_entries(root))
    blank = bb.stamp_tool_event(str(root), "Edit", "   ")
    mid = bb.read_board(str(root))["keys"].get("last_tool.Edit")
    mid_events = _entries(root)[mark:]
    next_ack = bb.stamp_tool_event(str(root), "Edit", "docs/next.md")
    final = bb.read_board(str(root))["keys"].get("last_tool.Edit")
    return {"blank": blank, "mid": mid, "mid_events": mid_events,
            "next": next_ack, "final": final}


CHECKS = (
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 0}
        and r["new"] == [] and r["keys"] == [],
        f"ack={r['ack']} new={r['new']} keys={r['keys']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 0}
        and r["new"] == [] and r["keys"] == [],
        f"ack={r['ack']} new={r['new']} keys={r['keys']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 0}
        and r["new"] == [] and r["keys"] == [],
        f"ack={r['ack']} new={r['new']} keys={r['keys']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 0}
        and r["new"] == [] and r["keys"] == []
        and r["cells"] == {} and r["alerts"] == [],
        f"ack={r['ack']} new={r['new']} keys={r['keys']} "
        f"cells={r['cells']} alerts={r['alerts']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True and r["ack"].get("touched") == 0
        and r["new"] == [] and r["keys"] == [] and r["cells"] == {},
        f"ack={r['ack']} new={r['new']} keys={r['keys']} "
        f"cells={r['cells']}",
    ),
    lambda root, r: (
        r["padded"]["ok"] is True
        and r["padded_stamp"]["value"] == "docs/padded.md"
        and [e["target"] for e in r["padded_events"]] == ["docs/padded.md"]
        and [e["tool"] for e in r["padded_events"]] == ["Edit"]
        and r["overlong"]["ok"] is True
        and r["overlong_stamp"]["value"] == ("src/" + "a" * 350)[:r["cap"]]
        and [e["target"] for e in r["overlong_events"]] == [
            ("src/" + "a" * 350)[:r["cap"]]],
        f"padded={r['padded']} stamped={r['padded_stamp']} "
        f"padded_new={r['padded_new']} overlong={r['overlong']} "
        f"overlong_stamp={r['overlong_stamp']} "
        f"overlong_new={r['overlong_new']} cap={r['cap']}",
    ),
    lambda root, r: (
        r["direct"] == {"ok": True, "touched": 0, "canvases": []}
        and len(r["direct_new"]) == 1
        and r["direct_new"][0]["event"] == "tool"
        and r["direct_new"][0]["tool"] == "bash"
        and r["direct_new"][0]["target"] == "anything.txt"
        and r["direct_stamp"]["value"] == "anything.txt"
        and r["touch"]["touched"] == 1
        and r["touch"]["canvases"] == ["c"]
        and [e["event"] for e in r["touch_new"]] == ["tool", "canvas_touch"]
        and r["cell"]["content"] == "Edit: a.md"
        and r["cell"]["kind"] == "auto"
        and r["touch_stamp"]["value"] == "docs/a.md"
        and r["touch_stamp"]["hook_event"] == "PostToolUse"
        and r["rebuilt_stamp"] == r["touch_stamp"]
        and r["rebuilt_cells"] == {"docs/a.md": r["cell"]}
        and r["drift"] is True,
        f"direct={r['direct']} direct_new={r['direct_new']} "
        f"direct_stamp={r['direct_stamp']} touch={r['touch']} "
        f"touch_new={r['touch_new']} cell={r['cell']} "
        f"touch_stamp={r['touch_stamp']} rebuilt_stamp={r['rebuilt_stamp']} "
        f"rebuilt_cells={r['rebuilt_cells']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["blank"] == {"ok": True, "touched": 0}
        and r["mid"] is not None and r["mid"]["value"] == "docs/original.md"
        and r["mid_events"] == []
        and r["next"] == {"ok": True, "touched": 0, "canvases": []}
        and r["final"] is not None and r["final"]["value"] == "docs/next.md",
        f"blank={r['blank']} mid={r['mid']} mid_events={r['mid_events']} "
        f"next={r['next']} final={r['final']}",
    ),
)

ACTIONS = (
    (_empty, _blank_case("")),
    (_empty, _blank_case("   ")),
    (_empty, _blank_case(None)),
    (_watched, _a4),
    (_watched, _a5),
    (_empty, _a6),
    (_watched, _a7),
    (_with_stamp, _a8),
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
    print(f"tool_stamp_blank_target_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
