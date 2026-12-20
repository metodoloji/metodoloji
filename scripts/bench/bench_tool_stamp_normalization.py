#!/usr/bin/env python3
"""bench_tool_stamp_normalization — does stamp_tool_event normalize its tool name and target?

    python3 scripts/bench/bench_tool_stamp_normalization.py --samples docs/experiments/E-401/raw/samples.jsonl
    python3 scripts/bench/bench_tool_stamp_normalization.py --broken   # rule-7 control

Probes:
  1. stamp_tool_event with a whitespace-only tool name returns ok true touched 0 and appends no event or last_tool key
  2. a padded tool name trims so last_tool.<trimmed> is stamped and no spaced last_tool key exists
  3. a padded tool name on a watched canvas matches and lands an auto cell whose content carries the trimmed tool prefix
  4. a padded target matching a watched docs prefix lands the auto cell keyed by the trimmed target path
  5. the stored tool event and last_tool value carry the trimmed target and tool
  6. a padded tool and target on _only_if_watched with no watched canvas stays a silent no-op without an event
  7. preserved invariant: an empty tool name still returns ok true touched 0 without an event, and a real stamp with a watched canvas appends tool plus canvas_touch events, stamps last_tool.<tool>, lands the auto cell with the tool prefix and lists the canvas touched
  8. preserved invariant: hook_event phase stamps survive snapshot loss via replay with doctor drift in sync and a padded tool keeps the same hook phase

`--broken` restores the pre-fix raw truncation so whitespace-only tool names
are stamped and padded tool and target spellings keep their whitespace.

The metric is `tool_stamp_normalization_accuracy`.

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

THRESHOLD = "tool_stamp_normalization_accuracy == 1.0"

PROBE_NAMES = (
    "stamp_tool_event with a whitespace-only tool name returns ok true touched 0 canvases empty and appends no event or last_tool key",
    "a padded tool name trims so last_tool.<trimmed> is stamped and no spaced last_tool key exists",
    "a padded tool name on a watched canvas matches and lands an auto cell whose content carries the trimmed tool prefix",
    "a padded target matching a watched docs prefix lands the auto cell keyed by the trimmed target path",
    "the stored tool event and last_tool value carry the trimmed target and tool",
    "a padded tool and target on _only_if_watched with no watched canvas stays a silent no-op without an event",
    "preserved invariant: an empty tool name still returns ok true touched 0 without an event, and a real stamp with a watched canvas appends tool plus canvas_touch events, stamps last_tool.<tool>, lands the auto cell with the tool prefix and lists the canvas touched",
    "preserved invariant: hook_event phase stamps survive snapshot loss via replay with doctor drift in sync and a padded tool keeps the same hook phase",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _install_control():
    if _BROKEN:
        bb._normalized_tool_name = lambda value: str(value or "")[:100]
        bb._normalized_tool_target = lambda value: str(value or "")[:bb.MAX_TEXT_LEN]


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="tool-stamp-name-"))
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


def _a1(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "   ", "docs/a.md")
    return {"ack": ack, "new": _entries(root)[mark:],
            "keys": list(bb.read_board(str(root))["keys"])}


def _a2(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "  Edit  ", "docs/a.md")
    return {"ack": ack, "new": _entries(root)[mark:],
            "keys": list(bb.read_board(str(root))["keys"])}


def _a3(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "  Edit  ", "docs/a.md",
                              _only_if_watched=True)
    board = bb.read_board(str(root))
    return {"ack": ack, "new": _entries(root)[mark:],
            "keys": list(board["keys"]),
            "cells": board["canvases"]["c"]["cells"]}


def _a4(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "Edit", "  docs/a.md  ",
                              _only_if_watched=True)
    board = bb.read_board(str(root))
    return {"ack": ack, "new": _entries(root)[mark:],
            "cells": board["canvases"]["c"]["cells"]}


def _a5(root):
    ack = bb.stamp_tool_event(str(root), "  Edit  ", "  docs/a.md  ")
    board = bb.read_board(str(root))
    tool_events = [e for e in _entries(root) if e.get("event") == "tool"]
    return {"ack": ack, "keys": list(board["keys"]),
            "tool_events": tool_events,
            "stamp": board["keys"].get("last_tool.Edit")}


def _a6(root):
    mark = len(_entries(root))
    ack = bb.stamp_tool_event(str(root), "  Edit  ", "  docs/a.md  ",
                              _only_if_watched=True)
    return {"ack": ack, "delta": _entries(root)[mark:],
            "keys": list(bb.read_board(str(root))["keys"])}


def _a7(root):
    blank = bb.stamp_tool_event(str(root), "", "docs/a.md")
    mark = len(_entries(root))
    real = bb.stamp_tool_event(str(root), "file_editor", "docs/a.md")
    new = _entries(root)[mark:]
    board = bb.read_board(str(root))
    return {"blank": blank, "real": real, "new": new,
            "keys": list(board["keys"]),
            "cells": board["canvases"]["c"]["cells"]}


def _a8(root):
    ack = bb.stamp_tool_event(str(root), "  Edit  ", "docs/a.md",
                              hook_event="PostToolUse")
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"ack": ack, "stamp": board["keys"].get("last_tool.Edit"),
            "rebuilt_stamp": rebuilt["keys"].get("last_tool.Edit"),
            "keys_after": list(rebuilt["keys"]),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 0}
        and r["new"] == [] and r["keys"] == [],
        f"ack={r['ack']} new={r['new']} keys={r['keys']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True
        and r["keys"] == ["last_tool.Edit"]
        and len(r["new"]) == 1 and r["new"][0].get("tool") == "Edit"
        and r["new"][0].get("target") == "docs/a.md",
        f"ack={r['ack']} new={r['new']} keys={r['keys']}",
    ),
    lambda root, r: (
        r["keys"] == ["last_tool.Edit"]
        and r["ack"].get("touched") == 1 and r["ack"].get("canvases") == ["c"]
        and "docs/a.md" in r["cells"]
        and r["cells"]["docs/a.md"]["content"] == "Edit: a.md",
        f"ack={r['ack']} new={r['new']} keys={r['keys']} cells={r['cells']}",
    ),
    lambda root, r: (
        r["ack"].get("touched") == 1 and r["ack"].get("canvases") == ["c"]
        and list(r["cells"]) == ["docs/a.md"]
        and r["cells"]["docs/a.md"]["content"] == "Edit: a.md",
        f"ack={r['ack']} new={r['new']} cells={r['cells']}",
    ),
    lambda root, r: (
        r["keys"] == ["last_tool.Edit"]
        and len(r["tool_events"]) == 1
        and r["tool_events"][0].get("tool") == "Edit"
        and r["tool_events"][0].get("target") == "docs/a.md"
        and r["stamp"] and r["stamp"].get("value") == "docs/a.md",
        f"keys={r['keys']} tool_events={r['tool_events']} stamp={r['stamp']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 0, "canvases": []}
        and r["delta"] == [] and r["keys"] == [],
        f"ack={r['ack']} delta={r['delta']} keys={r['keys']}",
    ),
    lambda root, r: (
        r["blank"] == {"ok": True, "touched": 0}
        and r["real"].get("touched") == 1 and r["real"].get("canvases") == ["c"]
        and [e.get("event") for e in r["new"]] == ["tool", "canvas_touch"]
        and r["new"][0].get("tool") == "file_editor"
        and r["new"][0].get("target") == "docs/a.md"
        and r["keys"] == ["last_tool.file_editor"]
        and r["cells"]["docs/a.md"]["content"] == "file_editor: a.md",
        f"blank={r['blank']} real={r['real']} new={r['new']} keys={r['keys']} cells={r['cells']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True and r["ack"].get("touched") == 1
        and r["stamp"] and r["stamp"].get("hook_event") == "PostToolUse"
        and r["rebuilt_stamp"] and r["rebuilt_stamp"].get("hook_event") == "PostToolUse"
        and r["keys_after"] == ["last_tool.Edit"]
        and r["drift"] is True,
        f"ack={r['ack']} stamp={r['stamp']} rebuilt_stamp={r['rebuilt_stamp']} keys_after={r['keys_after']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_empty, _a1),
    (_empty, _a2),
    (_watched, _a3),
    (_watched, _a4),
    (_empty, _a5),
    (_empty, _a6),
    (_watched, _a7),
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
    records = []
    for name, (setup, action), check in zip(PROBE_NAMES, ACTIONS, CHECKS):
        records.append(_probe(name, setup, action, check))
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"tool_stamp_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
