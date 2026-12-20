#!/usr/bin/env python3
"""bench_canvas_touch_hook_event — does canvas touch forward its hook-event phase?

    python3 scripts/bench/bench_canvas_touch_hook_event.py --samples docs/experiments/E-409/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_touch_hook_event.py --broken   # rule-7 control

Probes:
  1. CLI canvas touch with --hook-event PostToolUse on a watched canvas records hook_event PostToolUse on the tool event and folded last_tool key
  2. CLI canvas touch without --hook-event omits hook_event from the tool event and last_tool key
  3. CLI canvas touch with a whitespace-padded --hook-event records the trimmed phase
  4. CLI canvas touch with an overlong padded --hook-event records the first 40 characters of the trimmed phase
  5. CLI canvas touch with a whitespace-only --hook-event treats it as omitted and records no hook_event field
  6. direct canvas_touch with hook_event PostToolUse forwards the phase onto the tool event and folded last_tool key
  7. a recorded hook phase survives snapshot loss via event-log rebuild with identical last_tool hook_event and doctor drift in sync
  8. preserved invariant: canvas_touch matching no watched canvas stays a silent no-op without events or last_tool keys, a blank path is refused, and a matching touch still lands the auto cell and tool plus canvas_touch events

`--broken` restores the pre-fix canvas_touch that dropped the hook_event phase,
so the CLI flag and direct calls never reach the tool event or last_tool key.

The metric is `canvas_touch_hook_event_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "bb_cli_e409_bench", ROOT / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

THRESHOLD = "canvas_touch_hook_event_accuracy == 1.0"

PROBE_NAMES = (
    "CLI canvas touch with --hook-event PostToolUse on a watched canvas records hook_event PostToolUse on the tool event and folded last_tool key",
    "CLI canvas touch without --hook-event omits hook_event from the tool event and last_tool key",
    "CLI canvas touch with a whitespace-padded --hook-event records the trimmed phase",
    "CLI canvas touch with an overlong padded --hook-event records the first 40 characters of the trimmed phase",
    "CLI canvas touch with a whitespace-only --hook-event treats it as omitted and records no hook_event field",
    "direct canvas_touch with hook_event PostToolUse forwards the phase onto the tool event and folded last_tool key",
    "a recorded hook phase survives snapshot loss via event-log rebuild with identical last_tool hook_event and doctor drift in sync",
    "preserved invariant: canvas_touch matching no watched canvas stays a silent no-op without events or last_tool keys, a blank path is refused, and a matching touch still lands the auto cell and tool plus canvas_touch events",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        original = bb.canvas_touch

        def _drop_hook_event(project_root, path, *, tool="watch", hook_event=""):
            return original(project_root, path, tool=tool)

        bb.canvas_touch = _drop_hook_event


def _cli_touch(root, path, tool="watch", hook_event=""):
    args = SimpleNamespace(project_root=str(root), action="touch", path=path,
                           tool=tool, hook_event=hook_event)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.cmd_canvas(args)
    return json.loads(buf.getvalue())


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _tool_events(root) -> list[dict]:
    return [e for e in _entries(root) if e.get("event") == "tool"]


def _touch_events(root) -> list[dict]:
    return [e for e in _entries(root) if e.get("event") == "canvas_touch"]


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-hook-"))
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


def _watched(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_watch(str(root), "c", "docs/")


def _empty(root):
    pass


def _a1(root):
    ack = _cli_touch(root, "docs/a.md", tool="Edit", hook_event="PostToolUse")
    board = bb.read_board(str(root))
    return {"ack": ack, "keys": board["keys"],
            "tools": _tool_events(root),
            "cells": board["canvases"]["c"]["cells"]}


def _a2(root):
    ack = _cli_touch(root, "docs/a.md", tool="Edit", hook_event="")
    board = bb.read_board(str(root))
    return {"ack": ack, "keys": board["keys"],
            "tools": _tool_events(root)}


def _a3(root):
    ack = _cli_touch(root, "docs/a.md", tool="Edit",
                     hook_event="  PreToolUse  ")
    board = bb.read_board(str(root))
    return {"ack": ack, "keys": board["keys"],
            "tools": _tool_events(root)}


def _a4(root):
    long_phase = "  " + "p" * 60 + "  "
    ack = _cli_touch(root, "docs/a.md", tool="Edit", hook_event=long_phase)
    board = bb.read_board(str(root))
    return {"ack": ack, "keys": board["keys"],
            "tools": _tool_events(root)}


def _a5(root):
    ack = _cli_touch(root, "docs/a.md", tool="Edit", hook_event="   ")
    board = bb.read_board(str(root))
    return {"ack": ack, "keys": board["keys"],
            "tools": _tool_events(root)}


def _a6(root):
    ack = bb.canvas_touch(str(root), "docs/a.md", tool="Edit",
                          hook_event="PostToolUse")
    board = bb.read_board(str(root))
    return {"ack": ack, "keys": board["keys"],
            "tools": _tool_events(root)}


def _a7(root):
    ack = _cli_touch(root, "docs/a.md", tool="Edit", hook_event="PostToolUse")
    before = bb.read_board(str(root))
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"ack": ack, "before": before["keys"].get("last_tool.Edit"),
            "after": after["keys"].get("last_tool.Edit"),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a8(root):
    unmatched = bb.canvas_touch(str(root), "other/a.md", tool="Edit",
                                hook_event="PostToolUse")
    board_after_unmatched = bb.read_board(str(root))
    events_after_unmatched = _entries(root)
    blank = bb.canvas_touch(str(root), "   ", tool="Edit",
                            hook_event="PostToolUse")
    bb.canvas_create(str(root), "c")
    bb.canvas_watch(str(root), "c", "docs/")
    matched = bb.canvas_touch(str(root), "docs/a.md", tool="Edit",
                              hook_event="PostToolUse")
    board = bb.read_board(str(root))
    return {"unmatched": unmatched,
            "unmatched_keys": board_after_unmatched["keys"],
            "unmatched_events": events_after_unmatched,
            "blank": blank, "matched": matched,
            "cells": board["canvases"]["c"]["cells"],
            "tools": _tool_events(root),
            "touches": _touch_events(root)}


CHECKS = (
    lambda root, r: (
        r["ack"].get("ok") is True and r["ack"].get("touched") == 1
        and len(r["tools"]) == 1
        and r["tools"][0].get("hook_event") == "PostToolUse"
        and r["keys"]["last_tool.Edit"].get("hook_event") == "PostToolUse"
        and len(r["cells"]) == 1,
        f"ack={r['ack']} tools={r['tools']} key={r['keys'].get('last_tool.Edit')} cells={r['cells']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True and r["ack"].get("touched") == 1
        and len(r["tools"]) == 1
        and "hook_event" not in r["tools"][0]
        and "hook_event" not in r["keys"]["last_tool.Edit"],
        f"ack={r['ack']} tools={r['tools']} key={r['keys'].get('last_tool.Edit')}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True and r["ack"].get("touched") == 1
        and len(r["tools"]) == 1
        and r["tools"][0].get("hook_event") == "PreToolUse"
        and r["keys"]["last_tool.Edit"].get("hook_event") == "PreToolUse",
        f"ack={r['ack']} tools={r['tools']} key={r['keys'].get('last_tool.Edit')}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True and r["ack"].get("touched") == 1
        and len(r["tools"]) == 1
        and r["tools"][0].get("hook_event") == "p" * 40
        and r["keys"]["last_tool.Edit"].get("hook_event") == "p" * 40,
        f"ack={r['ack']} tools={r['tools']} key={r['keys'].get('last_tool.Edit')}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True and r["ack"].get("touched") == 1
        and len(r["tools"]) == 1
        and "hook_event" not in r["tools"][0]
        and "hook_event" not in r["keys"]["last_tool.Edit"],
        f"ack={r['ack']} tools={r['tools']} key={r['keys'].get('last_tool.Edit')}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 1, "canvases": ["c"]}
        and len(r["tools"]) == 1
        and r["tools"][0].get("hook_event") == "PostToolUse"
        and r["keys"]["last_tool.Edit"].get("hook_event") == "PostToolUse",
        f"ack={r['ack']} tools={r['tools']} key={r['keys'].get('last_tool.Edit')}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True and r["ack"].get("touched") == 1
        and r["before"] and r["before"].get("hook_event") == "PostToolUse"
        and r["after"] == r["before"]
        and r["after"].get("hook_event") == "PostToolUse"
        and r["drift"] is True,
        f"ack={r['ack']} before={r['before']} after={r['after']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["unmatched"] == {"ok": True, "touched": 0, "canvases": []}
        and r["unmatched_keys"] == {}
        and r["unmatched_events"] == []
        and r["blank"] == {"ok": False, "error": "canvas-touch needs --path"}
        and r["matched"] == {"ok": True, "touched": 1, "canvases": ["c"]}
        and list(r["cells"]) == ["docs/a.md"]
        and r["cells"]["docs/a.md"]["kind"] == "auto"
        and r["cells"]["docs/a.md"]["content"] == "Edit: a.md"
        and [e["event"] for e in r["tools"]] == ["tool"]
        and r["tools"][0].get("hook_event") == "PostToolUse"
        and len(r["touches"]) == 1,
        f"unmatched={r['unmatched']} keys={r['unmatched_keys']} events={r['unmatched_events']} blank={r['blank']} matched={r['matched']} cells={r['cells']} tools={r['tools']} touches={r['touches']}",
    ),
)

ACTIONS = (
    (_watched, _a1),
    (_watched, _a2),
    (_watched, _a3),
    (_watched, _a4),
    (_watched, _a5),
    (_watched, _a6),
    (_watched, _a7),
    (_empty, _a8),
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
    print(f"canvas_touch_hook_event_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
