#!/usr/bin/env python3
"""bench_alert_text_none_normalization — does alert text treat None as blank?

    python3 scripts/bench/bench_alert_text_none_normalization.py --samples docs/experiments/E-411/raw/samples.jsonl
    python3 scripts/bench/bench_alert_text_none_normalization.py --broken   # rule-7 control

Probes:
  1. post_alert on session with text None is refused with empty alert text and appends no event or alert
  2. post_alert with whitespace-only text is refused with no event or alert
  3. post_alert with a padded text stores the trimmed text and reports ok
  4. post_alert on session with an overlong padded text stores the first 200 characters of the trimmed text
  5. post_alert on a handoff channel with an overlong padded text stores the first 1000 characters of the trimmed text
  6. post_alert with text None on a handoff channel is refused and leaves no alert, event or witness anchor
  7. post_alert with text None does not dedup against or alter an existing alert, and integer text 123 still stringifies to 123
  8. preserved invariant: ordinary session and handoff alerts still store, subscription routing and key writes still raise alerts, the board rebuilds identically from the event log with doctor drift in sync, and post_handoff with an empty note still stores its key-colon text

`--broken` restores the pre-fix str(text).strip() conversion, so None becomes
the literal alert text 'None' instead of being refused as empty.

The metric is `alert_text_none_normalization_accuracy`.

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

THRESHOLD = "alert_text_none_normalization_accuracy == 1.0"

PROBE_NAMES = (
    "post_alert on session with text None is refused with empty alert text and appends no event or alert",
    "post_alert with whitespace-only text is refused with no event or alert",
    "post_alert with a padded text stores the trimmed text and reports ok",
    "post_alert on session with an overlong padded text stores the first 200 characters of the trimmed text",
    "post_alert on a handoff channel with an overlong padded text stores the first 1000 characters of the trimmed text",
    "post_alert with text None on a handoff channel is refused and leaves no alert, event or witness anchor",
    "post_alert with text None does not dedup against or alter an existing alert, and integer text 123 still stringifies to 123",
    "preserved invariant: ordinary session and handoff alerts still store, subscription routing and key writes still raise alerts, the board rebuilds identically from the event log with doctor drift in sync, and post_handoff with an empty note still stores its key-colon text",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        bb._normalized_arg = lambda value, cap: str(value).strip()[:cap]


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="alert-text-none-"))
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


def _a1(root):
    ack = bb.post_alert(str(root), "session", "info", None)
    return {"ack": ack, "alerts": bb.read_board(str(root))["alerts"],
            "events": _entries(root)}


def _a2(root):
    ack = bb.post_alert(str(root), "session", "info", "   \t ")
    return {"ack": ack, "alerts": bb.read_board(str(root))["alerts"],
            "events": _entries(root)}


def _a3(root):
    ack = bb.post_alert(str(root), "session", "info", "  hello world  ")
    return {"ack": ack, "alerts": bb.read_board(str(root))["alerts"]}


def _a4(root):
    ack = bb.post_alert(str(root), "session", "info",
                        "  " + "a" * 250 + "  ")
    return {"ack": ack, "alerts": bb.read_board(str(root))["alerts"]}


def _a5(root):
    ack = bb.post_alert(str(root), "handoff.ux", "info",
                        "  " + "h" * 1200 + "  ")
    return {"ack": ack, "alerts": bb.read_board(str(root))["alerts"]}


def _a6(root):
    ack = bb.post_alert(str(root), "handoff.ux", "handoff", None)
    board = bb.read_board(str(root))
    return {"ack": ack, "alerts": board["alerts"],
            "witness": board.get("witness", {}), "events": _entries(root)}


def _a7(root):
    first = bb.post_alert(str(root), "session", "info", "hello")
    before = bb.read_board(str(root))["alerts"]
    refused = bb.post_alert(str(root), "session", "info", None)
    after_refused = bb.read_board(str(root))["alerts"]
    numeric = bb.post_alert(str(root), "session", "info", 123)
    after_numeric = bb.read_board(str(root))["alerts"]
    return {"first": first, "refused": refused, "numeric": numeric,
            "before": before, "after_refused": after_refused,
            "after_numeric": after_numeric, "events": _entries(root)}


def _a8(root):
    bb.subscribe(str(root), "w", "E-*", channel="notes")
    session = bb.post_alert(str(root), "session", "info", "plain")
    routed = bb.write_key(str(root), "E-1", "state")
    handoff = bb.post_alert(str(root), "handoff.ux", "handoff", "E-1: baton")
    empty_note = bb.post_handoff(str(root), "review", "E-2", note="")
    before = bb.read_board(str(root))
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"session": session, "routed": routed, "handoff": handoff,
            "empty_note": empty_note, "before": before, "after": after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        r["ack"] == {"ok": False, "error": "empty alert text"}
        and r["alerts"] == [] and r["events"] == [],
        f"ack={r['ack']} alerts={r['alerts']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": False, "error": "empty alert text"}
        and r["alerts"] == [] and r["events"] == [],
        f"ack={r['ack']} alerts={r['alerts']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True
        and [a["text"] for a in r["alerts"]] == ["hello world"],
        f"ack={r['ack']} alerts={r['alerts']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True
        and len(r["alerts"]) == 1
        and r["alerts"][0]["text"] == "a" * 200,
        f"ack={r['ack']} alerts={r['alerts']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True
        and [a["channel"] for a in r["alerts"]] == ["handoff.ux"]
        and len(r["alerts"][0]["text"]) == 1000
        and r["alerts"][0]["text"] == "h" * 1000,
        f"ack={r['ack']} alerts={r['alerts']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": False, "error": "empty alert text"}
        and r["alerts"] == [] and r["witness"] == {}
        and r["events"] == [],
        f"ack={r['ack']} alerts={r['alerts']} witness={r['witness']} events={r['events']}",
    ),
    lambda root, r: (
        r["first"].get("ok") is True
        and r["refused"] == {"ok": False, "error": "empty alert text"}
        and r["after_refused"] == r["before"]
        and len(r["after_refused"]) == 1
        and r["after_refused"][0]["text"] == "hello"
        and r["numeric"].get("ok") is True
        and [a["text"] for a in r["after_numeric"]] == ["hello", "123"]
        and len(r["events"]) == 2,
        f"first={r['first']} refused={r['refused']} numeric={r['numeric']} before={r['before']} after_refused={r['after_refused']} after_numeric={r['after_numeric']} events={r['events']}",
    ),
    lambda root, r: (
        r["session"].get("ok") is True and r["routed"].get("ok") is True
        and r["handoff"].get("ok") is True
        and r["empty_note"].get("ok") is True
        and [(a["channel"], a["text"]) for a in r["before"]["alerts"]] == [
            ("session", "plain"),
            ("notes", "key 'E-1' updated (note)"),
            ("handoff.ux", "E-1: baton"),
            ("handoff.review", "E-2:"),
        ]
        and r["after"]["alerts"] == r["before"]["alerts"]
        and r["after"]["subscriptions"] == r["before"]["subscriptions"]
        and r["after"]["keys"] == r["before"]["keys"]
        and r["drift"] is True,
        f"session={r['session']} routed={r['routed']} handoff={r['handoff']} empty_note={r['empty_note']} before={r['before']} after={r['after']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_empty, _a1),
    (_empty, _a2),
    (_empty, _a3),
    (_empty, _a4),
    (_empty, _a5),
    (_empty, _a6),
    (_empty, _a7),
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
    print(f"alert_text_none_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
