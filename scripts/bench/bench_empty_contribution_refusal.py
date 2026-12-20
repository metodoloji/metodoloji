#!/usr/bin/env python3
"""bench_empty_contribution_refusal — is an empty contribution refused without an event?

    python3 scripts/bench/bench_empty_contribution_refusal.py --samples docs/experiments/E-391/raw/samples.jsonl
    python3 scripts/bench/bench_empty_contribution_refusal.py --broken   # rule-7 control

Probes:
  1. add_contribution with an empty what returns ok false with an error and appends no event
  2. add_contribution with a whitespace-only what returns ok false and appends no event
  3. repeated blank-what calls leave the contributions plane, event count and rebuild drift unchanged while existing contributions stay intact
  4. a named contribution with surrounding whitespace returns ok true with the trimmed who, appends one event and lands as the newest contribution
  5. multiple contributions keep insertion order and survive snapshot loss via event-log replay with identical entries and doctor drift in sync
  6. filling past MAX_CONTRIBUTIONS drops the oldest entries first, keeps the newest entries and replays identically after rebuild
  7. preserved invariant: an empty or whitespace who is still refused without an event, and a non-blank Unicode note persists intact
  8. preserved invariant: contributions coexist with keys and tags without disturbing them, and refused blank notes evict nothing from a full contributions plane

`--broken` disables blank-what validation so empty contributions append
events and blank entries, as the pre-fix path did.

The metric is `empty_contribution_refusal_accuracy`.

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

THRESHOLD = "empty_contribution_refusal_accuracy == 1.0"

PROBE_NAMES = (
    "add_contribution with an empty what returns ok false with an error and appends no event",
    "add_contribution with a whitespace-only what returns ok false and appends no event",
    "repeated blank-what calls leave the contributions plane, event count and rebuild drift unchanged while existing contributions stay intact",
    "a named contribution with surrounding whitespace returns ok true with the trimmed who, appends one event and lands as the newest contribution",
    "multiple contributions keep insertion order and survive snapshot loss via event-log replay with identical entries and doctor drift in sync",
    "filling past MAX_CONTRIBUTIONS drops the oldest entries first, keeps the newest entries and replays identically after rebuild",
    "preserved invariant: an empty or whitespace who is still refused without an event, and a non-blank Unicode note persists intact",
    "preserved invariant: contributions coexist with keys and tags without disturbing them, and refused blank notes evict nothing from a full contributions plane",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="empty-contribution-refusal-"))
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


def _noop_setup(root):
    pass


def _with_existing(root):
    bb.add_contribution(str(root), "a", "did a")


def _with_full_plane(root):
    for i in range(bb.MAX_CONTRIBUTIONS):
        bb.add_contribution(str(root), "w", f"note {i:03d}")


def _contribs(root):
    return [(c.get("who"), c.get("what"))
            for c in bb.read_board(str(root)).get("contributions", [])]


def _blank_once(root, value):
    mark = _events(root)
    ack = bb.add_contribution(str(root), "ux", value)
    return {"ack": ack, "delta": _events(root) - mark,
            "contribs": _contribs(root)}


def _blank_repeated(root):
    before = _contribs(root)
    mark = _events(root)
    a = bb.add_contribution(str(root), "ux", "")
    b = bb.add_contribution(str(root), "ux", "   ")
    events_after = _events(root)
    bb.rebuild(str(root))
    after = _contribs(root)
    return {"a": a, "b": b, "before": before, "after": after,
            "delta": events_after - mark,
            "events_after": events_after,
            "post_rebuild_events": _events(str(root)),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _named(root):
    mark = _events(root)
    ack = bb.add_contribution(str(root), "  ux  ", "  did the thing  ")
    return {"ack": ack, "delta": _events(root) - mark,
            "contribs": _contribs(root)}


def _ordered_replay(root):
    bb.add_contribution(str(root), "a", "first note")
    bb.add_contribution(str(root), "b", "second note")
    bb.add_contribution(str(root), "c", "third note")
    before = _contribs(root)
    snap = pathlib.Path(bb.board_paths(str(root))["snapshot"])
    if snap.exists():
        snap.unlink()
    bb.rebuild(str(root))
    after = _contribs(root)
    return {"before": before, "after": after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _cap_fifo(root):
    for i in range(bb.MAX_CONTRIBUTIONS + 3):
        bb.add_contribution(str(root), f"w{i:03d}", "x")
    before = _contribs(root)
    bb.rebuild(str(root))
    after = _contribs(root)
    return {"before": before, "after": after, "count": len(after),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _who_refused_and_unicode(root):
    mark = _events(root)
    a = bb.add_contribution(str(root), "", "note")
    b = bb.add_contribution(str(root), "   ", "note")
    refused_delta = _events(str(root)) - mark
    text = "Katkı ✓ — ürün notu"
    mark = _events(root)
    ack = bb.add_contribution(str(root), "ux", text)
    delta = _events(str(root)) - mark
    before = _contribs(root)
    bb.rebuild(str(root))
    after = _contribs(root)
    return {"a": a, "b": b, "refused_delta": refused_delta,
            "ack": ack, "delta": delta, "text": text,
            "before": before, "after": after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _coexist_and_full_refusal(root):
    bb.write_key(str(root), "k", "v")
    bb.add_tag(str(root), "t")
    for i in range(bb.MAX_CONTRIBUTIONS):
        bb.add_contribution(str(root), "w", f"note {i:03d}")
    before = _contribs(root)
    mark = _events(str(root))
    ack = bb.add_contribution(str(root), "ux", "   ")
    delta = _events(str(root)) - mark
    board = bb.read_board(str(root))
    return {"ack": ack, "delta": delta, "before": before,
            "after": _contribs(str(root)),
            "key": board["keys"].get("k", {}).get("value"),
            "tags": list(board["tags"])}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _noop_setup,
               lambda r: _blank_once(r, ""),
               lambda r, res: (res["ack"].get("ok") is False
                               and "error" in res["ack"]
                               and res["delta"] == 0
                               and res["contribs"] == [],
                               f"ack={res['ack']} delta={res['delta']}")),
        _probe(PROBE_NAMES[1], _noop_setup,
               lambda r: _blank_once(r, "   "),
               lambda r, res: (res["ack"].get("ok") is False
                               and "error" in res["ack"]
                               and res["delta"] == 0
                               and res["contribs"] == [],
                               f"ack={res['ack']} delta={res['delta']}")),
        _probe(PROBE_NAMES[2], _with_existing, _blank_repeated,
               lambda r, res: (res["a"].get("ok") is False
                               and res["b"].get("ok") is False
                               and res["delta"] == 0
                               and res["before"] == res["after"] == [("a", "did a")]
                               and res["post_rebuild_events"] == res["events_after"]
                               and res["events_after"] == 1
                               and res["drift"] is True,
                               f"delta={res['delta']} after={res['after']!r} "
                               f"drift={res['drift']!r}")),
        _probe(PROBE_NAMES[3], _noop_setup, _named,
               lambda r, res: (res["ack"].get("ok") is True
                               and res["ack"].get("who") == "ux"
                               and res["delta"] == 1
                               and res["contribs"] == [("ux", "did the thing")],
                               f"ack={res['ack']} delta={res['delta']} "
                               f"contribs={res['contribs']!r}")),
        _probe(PROBE_NAMES[4], _noop_setup, _ordered_replay,
               lambda r, res: (res["before"] == res["after"]
                               and res["before"] == [
                                   ("a", "first note"), ("b", "second note"),
                                   ("c", "third note")]
                               and res["drift"] is True,
                               f"before={res['before']!r} drift={res['drift']!r}")),
        _probe(PROBE_NAMES[5], _noop_setup, _cap_fifo,
               lambda r, res: (res["count"] == bb.MAX_CONTRIBUTIONS
                               and res["after"] == res["before"]
                               and res["after"][0] == ("w003", "x")
                               and res["after"][-1] == (
                                   f"w{bb.MAX_CONTRIBUTIONS + 2:03d}", "x")
                               and res["drift"] is True,
                               f"count={res['count']} first={res['after'][:1]!r} "
                               f"last={res['after'][-1:]!r} drift={res['drift']!r}")),
        _probe(PROBE_NAMES[6], _noop_setup, _who_refused_and_unicode,
               lambda r, res: (res["a"].get("ok") is False
                               and res["b"].get("ok") is False
                               and res["refused_delta"] == 0
                               and res["ack"].get("ok") is True
                               and res["delta"] == 1
                               and res["before"] == res["after"] == [
                                   ("ux", res["text"])]
                               and res["drift"] is True,
                               f"refused_delta={res['refused_delta']} "
                               f"before={res['before']!r} drift={res['drift']!r}")),
        _probe(PROBE_NAMES[7], _noop_setup, _coexist_and_full_refusal,
               lambda r, res: (res["ack"].get("ok") is False
                               and res["delta"] == 0
                               and res["before"] == res["after"]
                               and len(res["after"]) == bb.MAX_CONTRIBUTIONS
                               and res["after"][0] == ("w", "note 000")
                               and res["key"] == "v"
                               and res["tags"] == ["t"],
                               f"delta={res['delta']} len={len(res['after'])} "
                               f"first={res['after'][:1]!r} tags={res['tags']!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: blank contributions append events")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_contribute = bb.add_contribution
    if _BROKEN:
        def _pre_fix_add_contribution(project_root, who, what):
            if not str(who).strip():
                return {"ok": False, "error": "empty who"}
            event = {"event": "contribute",
                     "who": str(who).strip()[:200],
                     "what": str(what).strip()[:bb.MAX_TEXT_LEN],
                     "ts": bb.time.time()}

            def mut(board):
                bb._append_event(bb.board_paths(project_root), event)
                bb._apply_event(board, event)
                return board, {"ok": True, "who": event["who"]}

            return bb._mutate(project_root, mut)

        bb.add_contribution = _pre_fix_add_contribution
    try:
        results = _probes()
    finally:
        bb.add_contribution = original_contribute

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
    print(f"empty_contribution_refusal_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
