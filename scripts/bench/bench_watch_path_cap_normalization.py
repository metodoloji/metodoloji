#!/usr/bin/env python3
"""bench_watch_path_cap_normalization — does the tool target cap match the watch path budget?

    python3 scripts/bench/bench_watch_path_cap_normalization.py --samples docs/experiments/E-407/raw/samples.jsonl
    python3 scripts/bench/bench_watch_path_cap_normalization.py --broken   # rule-7 control

Probes:
  1. watching a 350-character path stores its first 300 characters and stamp_tool_event with the same 350-character path touches the canvas, landing the auto cell and the tool and canvas_touch events with the normalized path
  2. stamp_tool_event with a padded overlong watched path matches the watch and stores the trimmed 300-character target in the tool event and last_tool stamp
  3. a watched path of exactly 300 characters matches a padded 300-character touch and records the normalized target
  4. a short watched directory prefix still matches a nested target and a padded nested target
  5. an unrelated overlong path does not touch the canvas or append an auto cell while an overlong watch with a distinct prefix stays unmatched
  6. unwatching with the padded overlong spelling removes the stored watch and a later touch no longer lands a cell
  7. a retired canvas watching an overlong path receives no touch or auto cell
  8. preserved invariant: exact watches, duplicate watch no-op, unwatch of an absent path, the 300-character watch cap in a rebuilt snapshot, auto cell content and doctor drift stay unchanged

`--broken` restores the pre-fix 500-character tool target cap, so an overlong
watched path is stored at 300 characters while the same touch target keeps 350
and never matches the watch.

The metric is `watch_path_cap_normalization_accuracy`.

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

THRESHOLD = "watch_path_cap_normalization_accuracy == 1.0"

LONG350 = "a" * 350
CAP300 = "a" * 300
WATCH_CAP = 300

PROBE_NAMES = (
    "watching a 350-character path stores its first 300 characters and stamp_tool_event with the same 350-character path touches the canvas, landing the auto cell and the tool and canvas_touch events with the normalized path",
    "stamp_tool_event with a padded overlong watched path matches the watch and stores the trimmed 300-character target in the tool event and last_tool stamp",
    "a watched path of exactly 300 characters matches a padded 300-character touch and records the normalized target",
    "a short watched directory prefix still matches a nested target and a padded nested target",
    "an unrelated overlong path does not touch the canvas or append an auto cell while an overlong watch with a distinct prefix stays unmatched",
    "unwatching with the padded overlong spelling removes the stored watch and a later touch no longer lands a cell",
    "a retired canvas watching an overlong path receives no touch or auto cell",
    "preserved invariant: exact watches, duplicate watch no-op, unwatch of an absent path, the 300-character watch cap in a rebuilt snapshot, auto cell content and doctor drift stay unchanged",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        bb._normalized_tool_target = lambda value: str(value or "").strip()[:bb.MAX_TEXT_LEN]


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="watch-path-cap-"))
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


def _long_watch(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_watch(str(root), "c", LONG350)


def _padded_long_watch(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_watch(str(root), "c", "  " + LONG350 + "  ")


def _cap_watch(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_watch(str(root), "c", CAP300)


def _short_watch(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_watch(str(root), "c", "src/")


def _distinct_watch(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_watch(str(root), "c", "a" * 350)


def _retired_watch(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_watch(str(root), "c", LONG350)
    bb.retire(str(root), "c", reason="done")


def _invariant_board(root):
    bb.canvas_create(str(root), "c")
    bb.canvas_watch(str(root), "c", "docs/")


def _a1(root):
    ack = bb.stamp_tool_event(str(root), "Edit", LONG350)
    board = bb.read_board(str(root))
    return {"watch": board["canvases"]["c"]["watch"],
            "ack": ack,
            "cells": board["canvases"]["c"]["cells"],
            "keys": board["keys"],
            "events": [e for e in _entries(root)
                       if e.get("event") in ("tool", "canvas_touch")]}


def _a2(root):
    ack = bb.stamp_tool_event(str(root), "Edit", "  " + LONG350 + "  ")
    board = bb.read_board(str(root))
    return {"ack": ack, "cells": board["canvases"]["c"]["cells"],
            "keys": board["keys"],
            "events": [e for e in _entries(root)
                       if e.get("event") in ("tool", "canvas_touch")]}


def _a3(root):
    ack = bb.stamp_tool_event(str(root), "Edit", "  " + CAP300 + "  ")
    board = bb.read_board(str(root))
    return {"ack": ack, "cells": board["canvases"]["c"]["cells"],
            "keys": board["keys"],
            "events": [e for e in _entries(root)
                       if e.get("event") in ("tool", "canvas_touch")]}


def _a4(root):
    plain = bb.stamp_tool_event(str(root), "Edit", "src/a.py")
    padded = bb.stamp_tool_event(str(root), "Write", "  src/b.py  ")
    board = bb.read_board(str(root))
    return {"plain": plain, "padded": padded,
            "cells": board["canvases"]["c"]["cells"]}


def _a5(root):
    other = bb.stamp_tool_event(str(root), "Edit", "b" * 350)
    board = bb.read_board(str(root))
    return {"other": other, "cells": board["canvases"]["c"]["cells"],
            "keys": board["keys"],
            "events": [e for e in _entries(root)
                       if e.get("event") == "canvas_touch"]}


def _a6(root):
    removed = bb.canvas_watch(str(root), "c", "  " + LONG350 + "  ",
                             remove=True)
    touch = bb.stamp_tool_event(str(root), "Edit", LONG350)
    board = bb.read_board(str(root))
    return {"removed": removed, "touch": touch,
            "watch": board["canvases"]["c"]["watch"],
            "cells": board["canvases"]["c"]["cells"],
            "keys": board["keys"],
            "events": [e for e in _entries(root)
                       if e.get("event") == "canvas_touch"]}


def _a7(root):
    ack = bb.stamp_tool_event(str(root), "Edit", LONG350)
    board = bb.read_board(str(root))
    return {"ack": ack, "cells": board["canvases"]["c"]["cells"],
            "keys": board["keys"],
            "events": [e for e in _entries(root)
                       if e.get("event") in ("tool", "canvas_touch")]}


def _a8(root):
    duplicate = bb.canvas_watch(str(root), "c", "docs/")
    absent = bb.canvas_watch(str(root), "c", "nope/", remove=True)
    touch = bb.stamp_tool_event(str(root), "Edit", "docs/a.md")
    long_ack = bb.canvas_watch(str(root), "c", LONG350)
    before = bb.read_board(str(root))
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"duplicate": duplicate, "absent": absent, "touch": touch,
            "long_ack": long_ack, "before": before, "after": after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        r["watch"] == [CAP300]
        and r["ack"] == {"ok": True, "touched": 1, "canvases": ["c"]}
        and list(r["cells"]) == ["a" * 60]
        and r["cells"]["a" * 60]["kind"] == "auto"
        and r["cells"]["a" * 60]["content"].startswith("Edit: ")
        and r["keys"]["last_tool.Edit"]["value"] == CAP300
        and [e["event"] for e in r["events"]] == ["tool", "canvas_touch"]
        and r["events"][0]["target"] == CAP300
        and len(r["events"][0]["target"]) == WATCH_CAP
        and r["events"][1]["path"] == "a" * 60,
        f"watch_len={[len(w) for w in r['watch']]} ack={r['ack']} cells={list(r['cells'])} keys={r['keys']} events={[(e['event'], len(e.get('target', e.get('path', '')))) for e in r['events']]}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 1, "canvases": ["c"]}
        and list(r["cells"]) == ["a" * 60]
        and r["keys"]["last_tool.Edit"]["value"] == CAP300
        and r["events"][0]["target"] == CAP300
        and r["events"][1]["path"] == "a" * 60,
        f"ack={r['ack']} cells={list(r['cells'])} keys={r['keys']} events={[(e['event'], len(e.get('target', e.get('path', '')))) for e in r['events']]}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 1, "canvases": ["c"]}
        and list(r["cells"]) == ["a" * 60]
        and r["keys"]["last_tool.Edit"]["value"] == CAP300
        and r["events"][0]["target"] == CAP300
        and r["events"][1]["path"] == "a" * 60,
        f"ack={r['ack']} cells={list(r['cells'])} keys={r['keys']} events={[(e['event'], len(e.get('target', e.get('path', '')))) for e in r['events']]}",
    ),
    lambda root, r: (
        r["plain"] == {"ok": True, "touched": 1, "canvases": ["c"]}
        and r["padded"] == {"ok": True, "touched": 1, "canvases": ["c"]}
        and sorted(r["cells"]) == ["src/a.py", "src/b.py"]
        and r["cells"]["src/b.py"]["content"] == "Write: b.py",
        f"plain={r['plain']} padded={r['padded']} cells={r['cells']}",
    ),
    lambda root, r: (
        r["other"] == {"ok": True, "touched": 0, "canvases": []}
        and r["cells"] == {}
        and r["events"] == []
        and r["keys"]["last_tool.Edit"]["value"] == "b" * WATCH_CAP,
        f"other={r['other']} cells={r['cells']} keys={r['keys']} events={r['events']}",
    ),
    lambda root, r: (
        r["removed"].get("ok") is True
        and r["removed"].get("watch") == []
        and r["touch"] == {"ok": True, "touched": 0, "canvases": []}
        and r["watch"] == [] and r["cells"] == {}
        and r["events"] == []
        and r["keys"]["last_tool.Edit"]["value"] == CAP300,
        f"removed={r['removed']} touch={r['touch']} watch={r['watch']} cells={r['cells']} keys={r['keys']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "touched": 0, "canvases": []}
        and r["cells"] == {}
        and [e["event"] for e in r["events"]] == ["tool"]
        and r["events"][0]["target"] == CAP300
        and r["keys"]["last_tool.Edit"]["value"] == CAP300,
        f"ack={r['ack']} cells={r['cells']} keys={r['keys']} events={r['events']}",
    ),
    lambda root, r: (
        r["duplicate"] == {"ok": True, "canvas": "c", "watch": ["docs/"]}
        and r["absent"] == {"ok": True, "canvas": "c", "watch": ["docs/"]}
        and r["touch"] == {"ok": True, "touched": 1, "canvases": ["c"]}
        and r["long_ack"] == {"ok": True, "canvas": "c",
                              "watch": ["docs/", CAP300]}
        and r["before"]["canvases"]["c"]["watch"] == ["docs/", CAP300]
        and r["after"]["canvases"]["c"]["watch"] == ["docs/", CAP300]
        and r["before"]["canvases"]["c"]["cells"]
        == r["after"]["canvases"]["c"]["cells"]
        and r["after"]["canvases"]["c"]["cells"]["docs/a.md"]["content"]
        == "Edit: a.md"
        and r["after"]["keys"]["last_tool.Edit"]["value"] == "docs/a.md"
        and r["drift"] is True,
        f"duplicate={r['duplicate']} absent={r['absent']} touch={r['touch']} long_ack={r['long_ack']} before_watch={r['before']['canvases']['c']['watch']} after_watch={r['after']['canvases']['c']['watch']} cells={r['after']['canvases']['c']['cells']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_long_watch, _a1),
    (_padded_long_watch, _a2),
    (_cap_watch, _a3),
    (_short_watch, _a4),
    (_distinct_watch, _a5),
    (_long_watch, _a6),
    (_retired_watch, _a7),
    (_invariant_board, _a8),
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
    print(f"watch_path_cap_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
