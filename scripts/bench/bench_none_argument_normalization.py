#!/usr/bin/env python3
"""bench_none_argument_normalization — does the write plane treat None as blank, not 'None'?

    python3 scripts/bench/bench_none_argument_normalization.py --samples docs/experiments/E-410/raw/samples.jsonl
    python3 scripts/bench/bench_none_argument_normalization.py --broken   # rule-7 control

Probes:
  1. link with relation None stores the default related relation and neighbors reports related
  2. subscribe with channel None stores the session channel and post_alert with channel None routes to session for pending_alerts and consume_alerts None
  3. post_alert with kind None defaults to info without the unknown-kind warning naming 'None'
  4. canvas_set with kind None stores note and content None stores the empty string
  5. subscribe with None watcher or pattern, list_add with None item, link with None endpoint, add_tag with None, record_watcher with None and add_contribution with None who are all refused without events
  6. post_handoff and replace_handoff with None to or from_key are refused, and a None note renders as the key colon prefix with no 'None' text
  7. canvas_create, canvas_set and canvas_watch with None canvas name are refused, and read_canvas with None returns an empty canvas name that does not exist
  8. preserved invariant: exact relation, kind, channel and stage labels stay unchanged, list_add, tag, contribution, handoff and canvas_set work, and a snapshot rebuild keeps the folded board and doctor drift in sync

`--broken` restores the pre-fix str(value) conversion, so None becomes the
literal string 'None' in stored relations, channels, cell content, item text
and canvas names instead of defaulting or being refused.

The metric is `none_argument_normalization_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import io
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

THRESHOLD = "none_argument_normalization_accuracy == 1.0"

PROBE_NAMES = (
    "link with relation None stores the default related relation and neighbors reports related",
    "subscribe with channel None stores the session channel and post_alert with channel None routes to session for pending_alerts and consume_alerts None",
    "post_alert with kind None defaults to info without the unknown-kind warning naming 'None'",
    "canvas_set with kind None stores note and content None stores the empty string",
    "subscribe with None watcher or pattern, list_add with None item, link with None endpoint, add_tag with None, record_watcher with None and add_contribution with None who are all refused without events",
    "post_handoff and replace_handoff with None to or from_key are refused, and a None note renders as the key colon prefix with no 'None' text",
    "canvas_create, canvas_set and canvas_watch with None canvas name are refused, and read_canvas with None returns an empty canvas name that does not exist",
    "preserved invariant: exact relation, kind, channel and stage labels stay unchanged, list_add, tag, contribution, handoff and canvas_set work, and a snapshot rebuild keeps the folded board and doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        bb._normalized_arg = lambda value, cap: str(value).strip()[:cap]


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="none-arg-"))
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


def _canvas(root):
    bb.canvas_create(str(root), "c")


def _a1(root):
    ack = bb.link(str(root), "a", "b", relation=None)
    board = bb.read_board(str(root))
    return {"ack": ack, "links": board["links"],
            "neighbors": bb.neighbors(str(root), "a")}


def _a2(root):
    sub = bb.subscribe(str(root), "w", "k*", channel=None)
    alert = bb.post_alert(str(root), None, "info", "hello")
    board = bb.read_board(str(root))
    pending = bb.pending_alerts(str(root), None)
    consumed = bb.consume_alerts(str(root), None)
    return {"sub": sub, "alert": alert,
            "subscriptions": board["subscriptions"],
            "alerts": board["alerts"],
            "pending": pending, "consumed": consumed}


def _a3(root):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        ack = bb.post_alert(str(root), "session", None, "hello")
    board = bb.read_board(str(root))
    return {"ack": ack, "alerts": board["alerts"], "stderr": err.getvalue()}


def _a4(root):
    ack = bb.canvas_set(str(root), "c", "cell", None, kind=None)
    board = bb.read_board(str(root))
    return {"ack": ack, "cells": board["canvases"]["c"]["cells"]}


def _a5(root):
    results = {
        "subscribe_watcher": bb.subscribe(str(root), None, "k*"),
        "subscribe_pattern": bb.subscribe(str(root), "w", None),
        "list_add": bb.list_add(str(root), "k", None),
        "link_a": bb.link(str(root), None, "b"),
        "link_b": bb.link(str(root), "a", None),
        "add_tag": bb.add_tag(str(root), None),
        "record_watcher": bb.record_watcher(str(root), None),
        "contribution_who": bb.add_contribution(str(root), None, "note"),
        "contribution_what": bb.add_contribution(str(root), "who", None),
    }
    return {"results": results, "events": _entries(root)}


def _a6(root):
    results = {
        "post_to": bb.post_handoff(str(root), None, "E-1"),
        "post_from": bb.post_handoff(str(root), "ux", None),
        "replace_to": bb.replace_handoff(str(root), None, "E-1"),
        "replace_from": bb.replace_handoff(str(root), "ux", None),
    }
    ack = bb.post_handoff(str(root), "ux", "E-1", note=None)
    board = bb.read_board(str(root))
    return {"results": results, "ack": ack, "alerts": board["alerts"]}


def _a7(root):
    results = {
        "create": bb.canvas_create(str(root), None),
        "set": bb.canvas_set(str(root), None, "cell", "x"),
        "watch": bb.canvas_watch(str(root), None, "docs/"),
    }
    read = bb.read_canvas(str(root), None)
    return {"results": results, "read": read,
            "board": bb.read_board(str(root))}


def _a8(root):
    bb.link(str(root), "a", "b", relation="owns")
    bb.canvas_set(str(root), "c", "c1", "content", kind="decision")
    bb.subscribe(str(root), "w", "k*", channel="notes")
    bb.post_alert(str(root), "notes", "info", "n1")
    bb.list_add(str(root), "todo", "item1")
    bb.add_tag(str(root), "tag1")
    bb.add_contribution(str(root), "who", "what")
    bb.post_handoff(str(root), "ux", "E-1", note="note")
    before = bb.read_board(str(root))
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"before": before, "after": after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        r["ack"] == {"ok": True, "a": "a", "b": "b", "relation": "related"}
        and len(r["links"]) == 1
        and r["links"][0]["relation"] == "related"
        and r["neighbors"] == [
            {"node": "b", "relation": "related", "direction": "out"}],
        f"ack={r['ack']} links={r['links']} neighbors={r['neighbors']}",
    ),
    lambda root, r: (
        r["sub"] == {"ok": True, "watcher": "w", "pattern": "k*",
                     "channel": "session", "created": True}
        and r["alert"].get("channel") == "session"
        and [s["channel"] for s in r["subscriptions"]] == ["session"]
        and [a["channel"] for a in r["alerts"]] == ["session"]
        and len(r["pending"]) == 1 and len(r["consumed"]) == 1
        and r["consumed"][0]["text"] == "hello",
        f"sub={r['sub']} alert={r['alert']} subs={r['subscriptions']} alerts={r['alerts']} pending={r['pending']} consumed={r['consumed']}",
    ),
    lambda root, r: (
        r["ack"]["ok"] is True
        and [a["kind"] for a in r["alerts"]] == ["info"]
        and "unknown alert kind" not in r["stderr"],
        f"ack={r['ack']} alerts={r['alerts']} stderr={r['stderr']!r}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True and r["ack"].get("cells") == 1
        and r["cells"]["cell"]["kind"] == "note"
        and r["cells"]["cell"]["content"] == "",
        f"ack={r['ack']} cells={r['cells']}",
    ),
    lambda root, r: (
        all(v.get("ok") is False for v in r["results"].values())
        and "empty" in str(r["results"])
        and r["events"] == [],
        f"results={r['results']} events={r['events']}",
    ),
    lambda root, r: (
        all(v.get("ok") is False for v in r["results"].values())
        and r["ack"].get("ok") is True
        and [a["text"] for a in r["alerts"]] == ["E-1:"]
        and "None" not in [a["text"] for a in r["alerts"]][0],
        f"results={r['results']} ack={r['ack']} alerts={r['alerts']}",
    ),
    lambda root, r: (
        all(v.get("ok") is False for v in r["results"].values())
        and r["read"] == {"ok": True, "canvas": "", "exists": False,
                          "cells": {}}
        and r["board"]["canvases"] == {},
        f"results={r['results']} read={r['read']} canvases={r['board']['canvases']}",
    ),
    lambda root, r: (
        [l["relation"] for l in r["before"]["links"]] == ["owns"]
        and r["before"]["canvases"]["c"]["cells"]["c1"]["kind"] == "decision"
        and [s["channel"] for s in r["before"]["subscriptions"]] == ["notes"]
        and [a["channel"] for a in r["before"]["alerts"]]
        == ["notes", "handoff.ux"]
        and r["before"]["keys"]["todo"]["value"] == ["item1"]
        and r["before"]["tags"] == ["tag1"]
        and r["before"]["contributions"][0]["who"] == "who"
        and r["before"]["alerts"][-1]["text"] == "E-1: note"
        and r["after"]["keys"] == r["before"]["keys"]
        and r["after"]["links"] == r["before"]["links"]
        and r["after"]["canvases"] == r["before"]["canvases"]
        and r["after"]["subscriptions"] == r["before"]["subscriptions"]
        and r["after"]["alerts"] == r["before"]["alerts"]
        and r["after"]["tags"] == r["before"]["tags"]
        and r["after"]["contributions"] == r["before"]["contributions"]
        and r["drift"] is True,
        f"before={r['before']} after={r['after']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_empty, _a1),
    (_empty, _a2),
    (_empty, _a3),
    (_canvas, _a4),
    (_empty, _a5),
    (_empty, _a6),
    (_empty, _a7),
    (_canvas, _a8),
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
    print(f"none_argument_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
