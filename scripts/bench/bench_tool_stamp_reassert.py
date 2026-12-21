#!/usr/bin/env python3
"""bench_tool_stamp_reassert — does stamp_tool_event reassert a retired last_tool key?

    python3 scripts/bench/bench_tool_stamp_reassert.py --samples docs/experiments/E-426/raw/samples.jsonl
    python3 scripts/bench/bench_tool_stamp_reassert.py --broken   # rule-7 control

Probes:
  1. stamp_tool_event on a fresh board stamps last_tool.Edit with its target and leaves no retired marker
  2. a new direct stamp after retiring last_tool.Edit clears only its marker and stores the new target
  3. a watched touch after retiring last_tool.Edit clears the marker, lands the auto cell and keeps its hook phase
  4. reasserting last_tool.Edit leaves a retired last_tool.Bash marker and an unrelated retired key untouched
  5. rebuild after a tool-stamp reassert keeps the marker cleared, the key equal and doctor drift in sync
  6. padded and overlong targets after retirement still trim, cap and reassert last_tool.Edit
  7. preserved invariant: a blank target after retirement leaves the marker, key and event log untouched
  8. preserved invariant: a real watched touch on a non-retired board lands the auto cell, tool and canvas_touch events and keeps its hook phase across rebuild with doctor drift in sync

`--broken` restores the pre-fix tool fold that writes last_tool.<tool>
without clearing its retirement marker.

The metric is `tool_stamp_reassert_accuracy`.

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

THRESHOLD = "tool_stamp_reassert_accuracy == 1.0"

PROBE_NAMES = (
    "stamp_tool_event on a fresh board stamps last_tool.Edit with its target and leaves no retired marker",
    "a new direct stamp after retiring last_tool.Edit clears only its marker and stores the new target",
    "a watched touch after retiring last_tool.Edit clears the marker, lands the auto cell and keeps its hook phase",
    "reasserting last_tool.Edit leaves a retired last_tool.Bash marker and an unrelated retired key untouched",
    "rebuild after a tool-stamp reassert keeps the marker cleared, the key equal and doctor drift in sync",
    "padded and overlong targets after retirement still trim, cap and reassert last_tool.Edit",
    "preserved invariant: a blank target after retirement leaves the marker, key and event log untouched",
    "preserved invariant: a real watched touch on a non-retired board lands the auto cell, tool and canvas_touch events and keeps its hook phase across rebuild with doctor drift in sync",
)

_BROKEN = False

_PRODUCT_REASSERT = fold._reassert_tool_key


def _install_control():
    if _BROKEN:
        fold._reassert_tool_key = lambda board, key: None


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="tool-stamp-reassert-"))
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


def _retired_edit(root):
    bb.stamp_tool_event(str(root), "Edit", "docs/old.md")
    bb.retire(str(root), "last_tool.Edit", reason="old")


def _a1(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "Edit", "docs/a.md")
    board = bb.read_board(str(root))
    return {"ack": ack, "new": _entries(root)[mark:],
            "stamp": board["keys"].get("last_tool.Edit"),
            "retired": board["retired"]}


def _a2(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "Edit", "docs/b.md")
    board = bb.read_board(str(root))
    return {"ack": ack, "new": _entries(root)[mark:],
            "stamp": board["keys"].get("last_tool.Edit"),
            "retired": board["retired"]}


def _a3(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "Edit", "docs/b.md",
                              hook_event="PostToolUse", _only_if_watched=True)
    board = bb.read_board(str(root))
    return {"ack": ack, "new": _entries(root)[mark:],
            "stamp": board["keys"].get("last_tool.Edit"),
            "retired": board["retired"],
            "cells": board["canvases"]["c"]["cells"]}


def _a4(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "Edit", "docs/b.md")
    board = bb.read_board(str(root))
    return {"ack": ack, "new": _entries(root)[mark:],
            "stamp": board["keys"].get("last_tool.Edit"),
            "retired": board["retired"]}


def _a5(root):
    bb.stamp_tool_event(str(root), "Edit", "docs/new.md")
    before = bb.read_board(str(root))
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"before_key": before["keys"].get("last_tool.Edit"),
            "after_key": after["keys"].get("last_tool.Edit"),
            "before_retired": before["retired"],
            "after_retired": after["retired"],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a6(root):
    mark = len(_entries(root))
    padded = bb.stamp_tool_event(str(root), "Edit", "  docs/pad.md  ")
    padded_new = _entries(root)[mark:]
    board = bb.read_board(str(root))
    padded_key = board["keys"].get("last_tool.Edit")
    padded_retired = board["retired"]
    bb.retire(str(root), "last_tool.Edit", reason="again")
    mark2 = len(_entries(root))
    overlong = bb.stamp_tool_event(str(root), "Edit", "src/" + "a" * 350)
    overlong_new = _entries(root)[mark2:]
    board2 = bb.read_board(str(root))
    return {"padded": padded, "padded_new": padded_new,
            "padded_key": padded_key, "padded_retired": padded_retired,
            "overlong": overlong, "overlong_new": overlong_new,
            "overlong_key": board2["keys"].get("last_tool.Edit"),
            "overlong_retired": board2["retired"],
            "cap": bb.MAX_WATCH_PATH_LEN}


def _a7(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "Edit", "   ")
    board = bb.read_board(str(root))
    return {"ack": ack, "new": _entries(root)[mark:],
            "stamp": board["keys"].get("last_tool.Edit"),
            "retired": board["retired"]}


def _a8(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "Edit", "docs/a.md",
                              hook_event="PostToolUse", _only_if_watched=True)
    new = _entries(root)[mark:]
    before = bb.read_board(str(root))
    cell = before["canvases"]["c"]["cells"].get("docs/a.md")
    stamp = before["keys"].get("last_tool.Edit")
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"ack": ack, "new": new, "cell": cell, "stamp": stamp,
            "rebuilt_stamp": rebuilt["keys"].get("last_tool.Edit"),
            "rebuilt_cells": rebuilt["canvases"]["c"]["cells"],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _with_edit_bash_and_unrelated(root):
    bb.stamp_tool_event(str(root), "Edit", "docs/old.md")
    bb.stamp_tool_event(str(root), "Bash", "scripts/a.py")
    bb.write_key(str(root), "old", "v")
    bb.retire(str(root), "last_tool.Edit", reason="old edit")
    bb.retire(str(root), "last_tool.Bash", reason="old bash")
    bb.retire(str(root), "old", reason="old key")


CHECKS = (
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 0, "canvases": []}
        and len(r["new"]) == 1 and r["new"][0]["event"] == "tool"
        and r["new"][0]["tool"] == "Edit"
        and r["new"][0]["target"] == "docs/a.md"
        and r["stamp"] is not None and r["stamp"]["value"] == "docs/a.md"
        and r["stamp"]["type"] == "tool"
        and r["retired"] == {},
        f"ack={r['ack']} new={r['new']} stamp={r['stamp']} "
        f"retired={r['retired']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 0, "canvases": []}
        and len(r["new"]) == 1 and r["new"][0]["event"] == "tool"
        and r["new"][0]["target"] == "docs/b.md"
        and r["stamp"] is not None and r["stamp"]["value"] == "docs/b.md"
        and r["retired"] == {},
        f"ack={r['ack']} new={r['new']} stamp={r['stamp']} "
        f"retired={r['retired']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 1, "canvases": ["c"]}
        and [e["event"] for e in r["new"]] == ["tool", "canvas_touch"]
        and r["stamp"]["value"] == "docs/b.md"
        and r["stamp"].get("hook_event") == "PostToolUse"
        and r["retired"] == {}
        and r["cells"].get("docs/b.md", {}).get("content") == "Edit: b.md"
        and r["cells"].get("docs/b.md", {}).get("kind") == "auto",
        f"ack={r['ack']} new={r['new']} stamp={r['stamp']} "
        f"retired={r['retired']} cells={r['cells']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 0, "canvases": []}
        and r["stamp"]["value"] == "docs/b.md"
        and "last_tool.Edit" not in r["retired"]
        and "last_tool.Bash" in r["retired"]
        and "old" in r["retired"]
        and len(r["retired"]) == 2,
        f"ack={r['ack']} stamp={r['stamp']} retired={r['retired']}",
    ),
    lambda root, r: (
        r["before_key"] is not None
        and r["before_key"]["value"] == "docs/new.md"
        and r["after_key"] == r["before_key"]
        and r["before_retired"] == {}
        and r["after_retired"] == {}
        and r["drift"] is True,
        f"before_key={r['before_key']} after_key={r['after_key']} "
        f"before_retired={r['before_retired']} "
        f"after_retired={r['after_retired']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["padded"]["ok"] is True
        and [e.get("target") for e in r["padded_new"]
             if e.get("event") == "tool"] == ["docs/pad.md"]
        and r["padded_key"] is not None
        and r["padded_key"]["value"] == "docs/pad.md"
        and r["padded_retired"] == {}
        and r["overlong"]["ok"] is True
        and [e.get("target") for e in r["overlong_new"]
             if e.get("event") == "tool"] == [("src/" + "a" * 350)[:r["cap"]]]
        and r["overlong_key"] is not None
        and r["overlong_key"]["value"] == ("src/" + "a" * 350)[:r["cap"]]
        and r["overlong_retired"] == {},
        f"padded={r['padded']} padded_new={r['padded_new']} "
        f"padded_key={r['padded_key']} padded_retired={r['padded_retired']} "
        f"overlong={r['overlong']} overlong_new={r['overlong_new']} "
        f"overlong_key={r['overlong_key']} "
        f"overlong_retired={r['overlong_retired']} cap={r['cap']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 0}
        and r["new"] == []
        and r["stamp"] is not None and r["stamp"]["value"] == "docs/old.md"
        and "last_tool.Edit" in r["retired"]
        and r["retired"]["last_tool.Edit"]["reason"] == "old",
        f"ack={r['ack']} new={r['new']} stamp={r['stamp']} "
        f"retired={r['retired']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 1, "canvases": ["c"]}
        and [e["event"] for e in r["new"]] == ["tool", "canvas_touch"]
        and r["cell"] is not None
        and r["cell"]["content"] == "Edit: a.md"
        and r["cell"]["kind"] == "auto"
        and r["stamp"]["value"] == "docs/a.md"
        and r["stamp"].get("hook_event") == "PostToolUse"
        and r["rebuilt_stamp"] == r["stamp"]
        and r["rebuilt_cells"] == {"docs/a.md": r["cell"]}
        and r["drift"] is True,
        f"ack={r['ack']} new={r['new']} cell={r['cell']} stamp={r['stamp']} "
        f"rebuilt_stamp={r['rebuilt_stamp']} "
        f"rebuilt_cells={r['rebuilt_cells']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_empty, _a1),
    (_retired_edit, _a2),
    (_watched, _a3),
    (_with_edit_bash_and_unrelated, _a4),
    (_retired_edit, _a5),
    (_retired_edit, _a6),
    (_retired_edit, _a7),
    (_watched, _a8),
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    try:
        records = []
        for name, (setup, action), check in zip(PROBE_NAMES, ACTIONS, CHECKS):
            records.append(_probe(name, setup, action, check))
    finally:
        fold._reassert_tool_key = _PRODUCT_REASSERT
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"tool_stamp_reassert_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
