#!/usr/bin/env python3
"""bench_blank_optional_arguments — do blank optional arguments normalize like omitted ones?

    python3 scripts/bench/bench_blank_optional_arguments.py --samples docs/experiments/E-395/raw/samples.jsonl
    python3 scripts/bench/bench_blank_optional_arguments.py --broken   # rule-7 control

Probes:
  1. unlinking a pair with a whitespace-only relation removes every relation on that pair as an omitted relation would, appending one unlink event with no relation field
  2. unlinking an absent edge with a whitespace-only relation reports removed 0 and leaves the event log, updated stamp and snapshot bytes unchanged
  3. unlinking with a whitespace-padded explicit relation trims it and removes only the matching relation, leaving the other relation intact
  4. set_hot with a whitespace-only key on a focused board clears the hot key with one clear event and replay agrees
  5. set_hot with a whitespace-only key on an unfocused board is a no-op that appends no event and leaves updated and snapshot bytes unchanged
  6. canvas_focus with a whitespace-only name on a focused board clears hot_canvas with one clear event and replay agrees
  7. canvas_focus with a whitespace-only name on an unfocused board is a no-op that appends no event and leaves updated and snapshot bytes unchanged
  8. preserved invariant: a blank link relation still defaults to related, a padded explicit relation link trims it, unlink with a padded relation removes the edge, and real set_hot, set_hot clear, canvas_focus and canvas_focus clear calls still change state with one event each

`--broken` restores pre-fix raw-truthiness normalization so whitespace-only
optional arguments build events with empty keys/names/relations instead of the
cleared/omitted form.

The metric is `blank_optional_arguments_accuracy`.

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

THRESHOLD = "blank_optional_arguments_accuracy == 1.0"

PROBE_NAMES = (
    "unlinking a pair with a whitespace-only relation removes every relation on that pair as an omitted relation would, appending one unlink event with no relation field",
    "unlinking an absent edge with a whitespace-only relation reports removed 0 and leaves the event log, updated stamp and snapshot bytes unchanged",
    "unlinking with a whitespace-padded explicit relation trims it and removes only the matching relation, leaving the other relation intact",
    "set_hot with a whitespace-only key on a focused board clears the hot key with one clear event and replay agrees",
    "set_hot with a whitespace-only key on an unfocused board is a no-op that appends no event and leaves updated and snapshot bytes unchanged",
    "canvas_focus with a whitespace-only name on a focused board clears hot_canvas with one clear event and replay agrees",
    "canvas_focus with a whitespace-only name on an unfocused board is a no-op that appends no event and leaves updated and snapshot bytes unchanged",
    "preserved invariant: a blank link relation still defaults to related, a padded explicit relation link trims it, unlink with a padded relation removes the edge, and real set_hot, set_hot clear, canvas_focus and canvas_focus clear calls still change state with one event each",
)

_BROKEN = False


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


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="blank-optional-arguments-"))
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


def _plain(root):
    bb.write_key(str(root), "k", "v")


def _links_pair(root):
    bb.link(str(root), "a", "b", "r1")
    bb.link(str(root), "a", "b", "r2")


def _focused_key(root):
    bb.write_key(str(root), "k", "v", hot=True)


def _focused_canvas(root):
    bb.canvas_create(str(root), "c", focus=True)


def _unfocused_canvas(root):
    bb.canvas_create(str(root), "c")


def _real_seed(root):
    bb.write_key(str(root), "a", "1")
    bb.canvas_create(str(root), "c")


def _unlink_ws_wildcard(root):
    mark = len(_entries(root))
    ack = bb.unlink(str(root), "a", "b", relation="   ")
    new = _entries(root)[mark:]
    return {"ack": ack, "new": new, "links": bb.read_board(str(root))["links"]}


def _unlink_ws_absent(root):
    mark = _events(root)
    updated = _updated(root)
    snap = _snap_bytes(root)
    before_links = list(bb.read_board(str(root))["links"])
    ack = bb.unlink(str(root), "x", "y", relation="   ")
    return {"ack": ack, "delta": _events(root) - mark,
            "updated_same": _updated(root) == updated,
            "snap_same": _snap_bytes(root) == snap,
            "before_links": before_links,
            "after_links": bb.read_board(str(root))["links"]}


def _unlink_padded_relation(root):
    mark = len(_entries(root))
    ack = bb.unlink(str(root), "a", "b", relation="  r1  ")
    new = _entries(root)[mark:]
    return {"ack": ack, "new": new, "links": bb.read_board(str(root))["links"]}


def _hot_ws_focused(root):
    mark = len(_entries(root))
    updated = _updated(root)
    snap = _snap_bytes(root)
    ack = bb.set_hot(str(root), "   ")
    new = _entries(root)[mark:]
    after_board = bb.read_board(str(root))
    after_updated = after_board["updated"]
    after_snap = _snap_bytes(root)
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"ack": ack, "new": new, "hot": after_board.get("hot"),
            "updated_advanced": after_updated > updated,
            "snap_changed": after_snap != snap,
            "rebuilt_hot": rebuilt.get("hot"),
            "events_after": _events(root),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _hot_ws_unfocused(root):
    mark = _events(root)
    updated = _updated(root)
    snap = _snap_bytes(root)
    a = bb.set_hot(str(root), "   ")
    b = bb.set_hot(str(root), "   ")
    return {"a": a, "b": b, "delta": _events(root) - mark,
            "updated_same": _updated(root) == updated,
            "snap_same": _snap_bytes(root) == snap,
            "hot": bb.read_board(str(root)).get("hot")}


def _focus_ws_focused(root):
    mark = len(_entries(root))
    ack = bb.canvas_focus(str(root), "   ")
    new = _entries(root)[mark:]
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"ack": ack, "new": new, "hot_canvas": board.get("hot_canvas"),
            "rebuilt_hot_canvas": rebuilt.get("hot_canvas"),
            "events_after": _events(root),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _focus_ws_unfocused(root):
    mark = _events(root)
    updated = _updated(root)
    snap = _snap_bytes(root)
    ack = bb.canvas_focus(str(root), "   ")
    return {"ack": ack, "delta": _events(root) - mark,
            "updated_same": _updated(root) == updated,
            "snap_same": _snap_bytes(root) == snap,
            "hot_canvas": bb.read_board(str(root)).get("hot_canvas")}


def _preserved_real_calls(root):
    mark = _events(root)
    a = bb.link(str(root), "a", "c", "  blocks  ")
    link_delta = _events(root) - mark
    b = bb.link(str(root), "p", "q", relation="   ")
    blank_relations = [l["relation"] for l in bb.read_board(str(root))["links"]
                       if l.get("a") == "p" and l.get("b") == "q"]
    mark = _events(root)
    c = bb.unlink(str(root), "a", "c", relation=" blocks ")
    unlink_delta = _events(root) - mark
    links_after = bb.read_board(str(root))["links"]
    mark = _events(root)
    d = bb.set_hot(str(root), "a")
    hot_delta = _events(root) - mark
    hot_set = bb.read_board(str(root)).get("hot")
    mark = _events(root)
    e = bb.set_hot(str(root), None)
    clear_delta = _events(root) - mark
    hot_clear = bb.read_board(str(root)).get("hot")
    mark = _events(root)
    f = bb.canvas_focus(str(root), "c")
    focus_delta = _events(root) - mark
    focus_set = bb.read_board(str(root)).get("hot_canvas")
    mark = _events(root)
    g = bb.canvas_focus(str(root), None)
    unfocus_delta = _events(root) - mark
    focus_clear = bb.read_board(str(root)).get("hot_canvas")
    return {"a": a, "link_delta": link_delta, "b": b,
            "blank_relations": blank_relations, "c": c,
            "unlink_delta": unlink_delta, "links_after": links_after,
            "d": d, "hot_delta": hot_delta, "hot_set": hot_set,
            "e": e, "clear_delta": clear_delta, "hot_clear": hot_clear,
            "f": f, "focus_delta": focus_delta, "focus_set": focus_set,
            "g": g, "unfocus_delta": unfocus_delta,
            "focus_clear": focus_clear}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _links_pair, _unlink_ws_wildcard,
               lambda r, res: (res["ack"] == {"ok": True, "removed": 2}
                               and len(res["new"]) == 1
                               and res["new"][0].get("event") == "unlink"
                               and res["new"][0].get("a") == "a"
                               and res["new"][0].get("b") == "b"
                               and not res["new"][0].get("relation")
                               and res["links"] == [],
                               f"ack={res['ack']} new={res['new']!r} "
                               f"links={res['links']!r}")),
        _probe(PROBE_NAMES[1], _plain, _unlink_ws_absent,
               lambda r, res: (res["ack"] == {"ok": True, "removed": 0}
                               and res["delta"] == 0
                               and res["updated_same"]
                               and res["snap_same"]
                               and res["before_links"] == res["after_links"],
                               f"ack={res['ack']} delta={res['delta']} "
                               f"updated_same={res['updated_same']} "
                               f"snap_same={res['snap_same']}")),
        _probe(PROBE_NAMES[2], _links_pair, _unlink_padded_relation,
               lambda r, res: (res["ack"] == {"ok": True, "removed": 1}
                               and len(res["new"]) == 1
                               and res["new"][0].get("event") == "unlink"
                               and res["new"][0].get("relation") == "r1"
                               and len(res["links"]) == 1
                               and res["links"][0].get("relation") == "r2",
                               f"ack={res['ack']} new={res['new']!r} "
                               f"links={res['links']!r}")),
        _probe(PROBE_NAMES[3], _focused_key, _hot_ws_focused,
               lambda r, res: (res["ack"] == {"ok": True, "hot": None}
                               and len(res["new"]) == 1
                               and res["new"][0].get("event") == "hot"
                               and res["new"][0].get("clear") is True
                               and not res["new"][0].get("key")
                               and res["hot"] is None
                               and res["updated_advanced"]
                               and res["snap_changed"]
                               and res["rebuilt_hot"] is None
                               and res["drift"] is True,
                               f"ack={res['ack']} new={res['new']!r} "
                               f"hot={res['hot']!r} "
                               f"rebuilt_hot={res['rebuilt_hot']!r} "
                               f"drift={res['drift']!r}")),
        _probe(PROBE_NAMES[4], _plain, _hot_ws_unfocused,
               lambda r, res: (res["a"] == {"ok": True, "hot": None}
                               and res["b"] == {"ok": True, "hot": None}
                               and res["delta"] == 0
                               and res["updated_same"]
                               and res["snap_same"]
                               and res["hot"] is None,
                               f"a={res['a']} b={res['b']} delta={res['delta']} "
                               f"updated_same={res['updated_same']} "
                               f"snap_same={res['snap_same']}")),
        _probe(PROBE_NAMES[5], _focused_canvas, _focus_ws_focused,
               lambda r, res: (res["ack"] == {"ok": True, "hot_canvas": None}
                               and len(res["new"]) == 1
                               and res["new"][0].get("event") == "canvas_focus"
                               and res["new"][0].get("clear") is True
                               and not res["new"][0].get("name")
                               and res["hot_canvas"] is None
                               and res["rebuilt_hot_canvas"] is None
                               and res["drift"] is True,
                               f"ack={res['ack']} new={res['new']!r} "
                               f"hot_canvas={res['hot_canvas']!r} "
                               f"rebuilt={res['rebuilt_hot_canvas']!r} "
                               f"drift={res['drift']!r}")),
        _probe(PROBE_NAMES[6], _unfocused_canvas, _focus_ws_unfocused,
               lambda r, res: (res["ack"] == {"ok": True, "hot_canvas": None}
                               and res["delta"] == 0
                               and res["updated_same"]
                               and res["snap_same"]
                               and res["hot_canvas"] is None,
                               f"ack={res['ack']} delta={res['delta']} "
                               f"updated_same={res['updated_same']} "
                               f"snap_same={res['snap_same']}")),
        _probe(PROBE_NAMES[7], _real_seed, _preserved_real_calls,
               lambda r, res: (res["a"].get("relation") == "blocks"
                               and res["link_delta"] == 1
                               and res["b"].get("relation") == "related"
                               and res["blank_relations"] == ["related"]
                               and res["c"] == {"ok": True, "removed": 1}
                               and res["unlink_delta"] == 1
                               and all(l.get("a") != "a" or l.get("b") != "c"
                                       for l in res["links_after"])
                               and res["d"] == {"ok": True, "hot": "a"}
                               and res["hot_delta"] == 1
                               and res["hot_set"] == "a"
                               and res["e"] == {"ok": True, "hot": None}
                               and res["clear_delta"] == 1
                               and res["hot_clear"] is None
                               and res["f"] == {"ok": True, "hot_canvas": "c"}
                               and res["focus_delta"] == 1
                               and res["focus_set"] == "c"
                               and res["g"] == {"ok": True, "hot_canvas": None}
                               and res["unfocus_delta"] == 1
                               and res["focus_clear"] is None,
                               f"a={res['a']} b={res['b']} c={res['c']} "
                               f"d={res['d']} e={res['e']} f={res['f']} "
                               f"g={res['g']} deltas={res['link_delta']}/"
                               f"{res['unlink_delta']}/{res['hot_delta']}/"
                               f"{res['clear_delta']}/{res['focus_delta']}/"
                               f"{res['unfocus_delta']}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: raw truthiness lets blank optional arguments produce empty-key/name/relation events")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_blank = bb._optional_blank
    if _BROKEN:
        bb._optional_blank = lambda value: value is None
    try:
        results = _probes()
    finally:
        bb._optional_blank = original_blank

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
    print(f"blank_optional_arguments_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
