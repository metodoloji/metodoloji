#!/usr/bin/env python3
"""bench_canvas_create_grid_validation — does canvas create validate its grid?

    python3 scripts/bench/bench_canvas_create_grid_validation.py --samples docs/experiments/E-424/raw/samples.jsonl
    python3 scripts/bench/bench_canvas_create_grid_validation.py --broken   # rule-7 control

Probes:
  1. canvas_create with an unparsable grid string is refused with an error, creates no canvas and appends no event
  2. canvas_create with a blank or whitespace-only grid string is refused with an error, creates no canvas and appends no event
  3. canvas_create with a non-string, non-list grid value is refused with no canvas and no event
  4. canvas_create with a malformed list or tuple grid is refused with no canvas and no event
  5. valid grid strings still trim, parse case-insensitively, clamp to bounds and store the parsed grid
  6. valid list and tuple grids still parse and store the parsed grid
  7. preserved invariant: omitted grid None still creates a free canvas, and retrieving an existing canvas stays a no-op success keeping its stored grid
  8. preserved invariant: refused calls leave snapshot and event log untouched, valid focused creates replay identically across a rebuild with doctor drift in sync

`--broken` disables the create-grid validity guard, restoring the pre-fix
silent coercion of unparsable grids to a free canvas.

The metric is `canvas_create_grid_validation_accuracy`.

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
from modules import blackboard_canvas as cv  # noqa: E402

THRESHOLD = "canvas_create_grid_validation_accuracy == 1.0"

PROBE_NAMES = (
    "canvas_create with an unparsable grid string is refused with an error, creates no canvas and appends no event",
    "canvas_create with a blank or whitespace-only grid string is refused with an error, creates no canvas and appends no event",
    "canvas_create with a non-string, non-list grid value is refused with no canvas and no event",
    "canvas_create with a malformed list or tuple grid is refused with no canvas and no event",
    "valid grid strings still trim, parse case-insensitively, clamp to bounds and store the parsed grid",
    "valid list and tuple grids still parse and store the parsed grid",
    "preserved invariant: omitted grid None still creates a free canvas, and retrieving an existing canvas stays a no-op success keeping its stored grid",
    "preserved invariant: refused calls leave snapshot and event log untouched, valid focused creates replay identically across a rebuild with doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        cv._valid_create_grid = lambda spec, parsed: True


def _events(root, kind=None) -> list[dict]:
    rows = bb.event_entries(bb.board_paths(str(root)))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="canvas-create-grid-validate-"))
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


def _empty_setup(root):
    pass


def _a1(root):
    bad = ("bogus", "3x", "x4", "3x4x5", "4*4", "abc")
    acks = [bb.canvas_create(str(root), f"c{i}", grid=grid)
            for i, grid in enumerate(bad)]
    return {"acks": acks, "canvases": bb.read_board(str(root))["canvases"],
            "events": _events(root)}


def _a2(root):
    acks = [bb.canvas_create(str(root), f"b{i}", grid=grid)
            for i, grid in enumerate(("", "   ", "\t\n"))]
    return {"acks": acks, "canvases": bb.read_board(str(root))["canvases"],
            "events": _events(root)}


def _a3(root):
    bad = (True, 4, 4.5, [1], [1, 2, 3], {"w": 1, "h": 2})
    acks = [bb.canvas_create(str(root), f"t{i}", grid=grid)
            for i, grid in enumerate(bad)]
    return {"acks": acks, "canvases": bb.read_board(str(root))["canvases"],
            "events": _events(root)}


def _a4(root):
    bad = ([1, "a"], ("x", 2), ["1", "y"], [None, 2], [[1, 2], 3])
    acks = [bb.canvas_create(str(root), f"m{i}", grid=grid)
            for i, grid in enumerate(bad)]
    return {"acks": acks, "canvases": bb.read_board(str(root))["canvases"],
            "events": _events(root)}


def _a5(root):
    specs = ((" 6x3 ", [6, 3]), ("8X2", [8, 2]), ("0x5", [1, 5]),
             ("999x999", [bb.MAX_GRID, bb.MAX_GRID]), ("1x1", [1, 1]))
    acks = []
    for i, (grid, _expected) in enumerate(specs):
        acks.append(bb.canvas_create(str(root), f"s{i}", grid=grid))
    board = bb.read_board(str(root))
    events = _events(root, "canvas_create")
    return {"acks": acks, "specs": [expected for _grid, expected in specs],
            "grids": [board["canvases"][f"s{i}"]["grid"]
                      for i in range(len(specs))],
            "event_grids": [e.get("grid") for e in events]}


def _a6(root):
    specs = ([7, 5], (2, 3), (" 4 ", "2"))
    acks = [bb.canvas_create(str(root), f"l{i}", grid=grid)
            for i, grid in enumerate(specs)]
    board = bb.read_board(str(root))
    events = _events(root, "canvas_create")
    return {"acks": acks,
            "grids": [board["canvases"][f"l{i}"]["grid"]
                      for i in range(len(specs))],
            "event_grids": [e.get("grid") for e in events]}


def _a7(root):
    free = bb.canvas_create(str(root), "free")
    after_free = len(_events(root, "canvas_create"))
    sized = bb.canvas_create(str(root), "s", grid="4x4")
    after_sized = len(_events(root, "canvas_create"))
    again_none = bb.canvas_create(str(root), "s")
    again_other = bb.canvas_create(str(root), "s", grid="8x8")
    board = bb.read_board(str(root))
    return {"free": free, "sized": sized, "again_none": again_none,
            "again_other": again_other,
            "after_free": after_free, "after_sized": after_sized,
            "after_all": len(_events(root, "canvas_create")),
            "free_grid": board["canvases"]["free"]["grid"],
            "sized_grid": board["canvases"]["s"]["grid"]}


def _a8(root):
    bb.canvas_create(str(root), "keep", grid="4x4")
    board_before = bb.read_board(str(root))
    events_before = _events(root)
    refused = [bb.canvas_create(str(root), "bad", grid="bogus"),
               bb.canvas_create(str(root), "keep", grid="3x"),
               bb.canvas_create(str(root), "keep2", grid="   ")]
    board_after = bb.read_board(str(root))
    events_after = _events(root)
    good = bb.canvas_create(str(root), "good", grid=" 5x2 ", focus=True)
    board_final = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"refused": refused, "board_unchanged":
            board_after["canvases"] == board_before["canvases"],
            "events_unchanged": events_after == events_before,
            "bad_created": "bad" in board_after["canvases"],
            "good": good,
            "good_grid": board_final["canvases"]["good"]["grid"],
            "hot_canvas": board_final["hot_canvas"],
            "canvases_equal": rebuilt["canvases"] == board_final["canvases"],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


REFUSAL = {"ok": False, "error": "canvas-create needs a valid --grid WxH"}

CHECKS = (
    lambda root, r: (
        r["acks"] == [REFUSAL] * 6 and r["canvases"] == {}
        and r["events"] == [],
        f"acks={r['acks']} canvases={r['canvases']} events={r['events']}",
    ),
    lambda root, r: (
        r["acks"] == [REFUSAL] * 3 and r["canvases"] == {}
        and r["events"] == [],
        f"acks={r['acks']} canvases={r['canvases']} events={r['events']}",
    ),
    lambda root, r: (
        r["acks"] == [REFUSAL] * 6 and r["canvases"] == {}
        and r["events"] == [],
        f"acks={r['acks']} canvases={r['canvases']} events={r['events']}",
    ),
    lambda root, r: (
        r["acks"] == [REFUSAL] * 5 and r["canvases"] == {}
        and r["events"] == [],
        f"acks={r['acks']} canvases={r['canvases']} events={r['events']}",
    ),
    lambda root, r: (
        [a["ok"] for a in r["acks"]] == [True] * 5
        and [a["grid"] for a in r["acks"]] == r["specs"]
        and r["grids"] == r["specs"]
        and r["event_grids"] == r["specs"],
        f"acks={r['acks']} specs={r['specs']} grids={r['grids']} "
        f"event_grids={r['event_grids']}",
    ),
    lambda root, r: (
        [a["ok"] for a in r["acks"]] == [True] * 3
        and r["grids"] == [[7, 5], [2, 3], [4, 2]]
        and r["event_grids"] == [[7, 5], [2, 3], [4, 2]],
        f"acks={r['acks']} grids={r['grids']} "
        f"event_grids={r['event_grids']}",
    ),
    lambda root, r: (
        r["free"]["ok"] is True and r["free"]["grid"] is None
        and r["free"]["existed"] is False and r["after_free"] == 1
        and r["sized"]["ok"] is True and r["sized"]["grid"] == [4, 4]
        and r["after_sized"] == 2 and r["after_all"] == 2
        and r["again_none"] == {"ok": True, "canvas": "s",
                                "grid": [4, 4], "existed": True,
                                "focused": False}
        and r["again_other"] == {"ok": True, "canvas": "s",
                                 "grid": [4, 4], "existed": True,
                                 "focused": False}
        and r["free_grid"] is None and r["sized_grid"] == [4, 4],
        f"free={r['free']} sized={r['sized']} again_none={r['again_none']} "
        f"again_other={r['again_other']} counts={r['after_free']}/"
        f"{r['after_sized']}/{r['after_all']} free_grid={r['free_grid']} "
        f"sized_grid={r['sized_grid']}",
    ),
    lambda root, r: (
        r["refused"] == [REFUSAL, REFUSAL, REFUSAL]
        and r["board_unchanged"] is True
        and r["events_unchanged"] is True
        and r["bad_created"] is False
        and r["good"]["ok"] is True and r["good"]["grid"] == [5, 2]
        and r["good"]["focused"] is True
        and r["good_grid"] == [5, 2]
        and r["hot_canvas"] == "good"
        and r["canvases_equal"] is True
        and r["drift"] is True,
        f"refused={r['refused']} board_unchanged={r['board_unchanged']} "
        f"events_unchanged={r['events_unchanged']} "
        f"bad_created={r['bad_created']} good={r['good']} "
        f"good_grid={r['good_grid']} hot_canvas={r['hot_canvas']} "
        f"canvases_equal={r['canvases_equal']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_empty_setup, _a1),
    (_empty_setup, _a2),
    (_empty_setup, _a3),
    (_empty_setup, _a4),
    (_empty_setup, _a5),
    (_empty_setup, _a6),
    (_empty_setup, _a7),
    (_empty_setup, _a8),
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
    print(f"canvas_create_grid_validation_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
