#!/usr/bin/env python3
"""bench_alert_channel_text_budget — does the alert text budget follow the normalized channel?

    python3 scripts/bench/bench_alert_channel_text_budget.py --samples docs/experiments/E-396/raw/samples.jsonl
    python3 scripts/bench/bench_alert_channel_text_budget.py --broken   # rule-7 control

Probes:
  1. posting a 300-character retired alert to a whitespace-padded handoff channel keeps all 300 characters under the trimmed channel, matching the unpadded spelling
  2. a 1200-character note on a padded handoff channel is cut to MAX_HANDOFF_TEXT, not MAX_ALERT_TEXT, with the same prefix and length as the unpadded call
  3. a whitespace-only channel falls back to session and keeps the 200-character alert budget
  4. a padded non-handoff channel stores the trimmed channel and keeps the 200-character alert budget
  5. a padded handoff alert survives snapshot loss via event-log replay with the full note, trimmed channel and doctor drift in sync
  6. posting the same 300-character retired alert first with a padded handoff channel and then with the unpadded channel dedups to one alert and reports duplicate true
  7. preserved invariant: post_handoff keeps a long lesson up to MAX_HANDOFF_TEXT and blank alert text is still refused without an event
  8. preserved invariant: a later alert oversize text on each spelling truncates identically and event entries carry the trimmed channel and the same bounded text

`--broken` restores the pre-fix raw-channel budget selection so a padded
handoff channel is cut at MAX_ALERT_TEXT instead of MAX_HANDOFF_TEXT.

The metric is `alert_channel_text_budget_accuracy`.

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

THRESHOLD = "alert_channel_text_budget_accuracy == 1.0"

PROBE_NAMES = (
    "posting a 300-character retired alert to a whitespace-padded handoff channel keeps all 300 characters under the trimmed channel, matching the unpadded spelling",
    "a 1200-character note on a padded handoff channel is cut to MAX_HANDOFF_TEXT, not MAX_ALERT_TEXT, with the same prefix and length as the unpadded call",
    "a whitespace-only channel falls back to session and keeps the 200-character alert budget",
    "a padded non-handoff channel stores the trimmed channel and keeps the 200-character alert budget",
    "a padded handoff alert survives snapshot loss via event-log replay with the full note, trimmed channel and doctor drift in sync",
    "posting the same 300-character retired alert first with a padded handoff channel and then with the unpadded channel dedups to one alert and reports duplicate true",
    "preserved invariant: post_handoff keeps a long lesson up to MAX_HANDOFF_TEXT and blank alert text is still refused without an event",
    "preserved invariant: a later alert oversize text on each spelling truncates identically and event entries carry the trimmed channel and the same bounded text",
)

_BROKEN = False


def _install_control():
    if not _BROKEN:
        return
    bb._alert_text_cap = lambda channel: (
        bb.MAX_HANDOFF_TEXT
        if str(channel).startswith("handoff.")
        else bb.MAX_ALERT_TEXT)


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _alerts(root) -> list[dict]:
    return bb.read_board(str(root))["alerts"]


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="alert-channel-budget-"))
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


def _padded_handoff_300(root):
    text = "r:" + "A" * 298
    ack = bb.post_alert(str(root), " handoff.ux ", "retired", text)
    return {"ack": ack, "alerts": _alerts(root), "text": text}


def _padded_handoff_1200(root):
    text = "r:" + "B" * 1199
    ack_padded = bb.post_alert(str(root), " handoff.ux ", "handoff", text)
    p2 = pathlib.Path(tempfile.mkdtemp(prefix="alert-channel-budget-pair-"))
    try:
        ack_plain = bb.post_alert(str(p2), "handoff.ux", "handoff", text)
        plain_rec = bb.read_board(str(p2))["alerts"][0]
    finally:
        shutil.rmtree(p2, ignore_errors=True)
    return {"ack_padded": ack_padded, "ack_plain": ack_plain,
            "alerts": _alerts(root), "plain": plain_rec}


def _ws_channel(root):
    text = "C" * 500
    ack = bb.post_alert(str(root), "   ", "info", text)
    return {"ack": ack, "alerts": _alerts(root)}


def _padded_notes(root):
    text = "D" * 500
    ack = bb.post_alert(str(root), "  notes  ", "info", text)
    return {"ack": ack, "alerts": _alerts(root)}


def _dedup_spellings(root):
    text = "F" * 300
    first = bb.post_alert(str(root), " handoff.ux ", "retired", text)
    second = bb.post_alert(str(root), "handoff.ux", "retired", text)
    return {"first": first, "second": second, "alerts": _alerts(root)}


def _preserved_real(root):
    text = "G" * 450
    ack = bb.post_handoff(str(root), "ux", "story.1", text)
    alerts = _alerts(root)
    mark = _events(root)
    blank = bb.post_alert(str(root), "handoff.ux", "info", "   ")
    delta = _events(root) - mark
    return {"ack": ack, "alerts": alerts, "blank": blank, "delta": delta}


def _oversize_spellings(root):
    text = "H" * 1200
    a1 = bb.post_alert(str(root), " handoff.ux ", "info", text)
    a2 = bb.post_alert(str(root), "handoff.ux", "info", text)
    entries = [e for e in _entries(root) if e.get("event") == "alert"]
    return {"a1": a1, "a2": a2, "alerts": _alerts(root), "entries": entries}


CHECKS = (
    lambda root, r: (
        len(r["alerts"]) == 1
        and r["alerts"][0]["channel"] == "handoff.ux"
        and r["alerts"][0]["text"] == r["text"]
        and len(r["alerts"][0]["text"]) == 300
        and r["ack"].get("ok") is True,
        f"alerts={[(a['channel'], len(a['text'])) for a in r['alerts']]} ack={r['ack']}",
    ),
    lambda root, r: (
        len(r["alerts"]) == 1
        and r["alerts"][0]["channel"] == "handoff.ux"
        and len(r["alerts"][0]["text"]) == bb.MAX_HANDOFF_TEXT
        and r["alerts"][0]["text"] == r["plain"]["text"]
        and r["ack_padded"].get("ok") is True,
        f"padded=({r['alerts'][0]['channel'] if r['alerts'] else None}, {len(r['alerts'][0]['text']) if r['alerts'] else 0}) "
        f"plain={len(r['plain']['text'])} cap={bb.MAX_HANDOFF_TEXT}/{bb.MAX_ALERT_TEXT}",
    ),
    lambda root, r: (
        len(r["alerts"]) == 1
        and r["alerts"][0]["channel"] == "session"
        and len(r["alerts"][0]["text"]) == bb.MAX_ALERT_TEXT
        and r["ack"].get("channel") == "session",
        f"alerts={[(a['channel'], len(a['text'])) for a in r['alerts']]} ack={r['ack']}",
    ),
    lambda root, r: (
        len(r["alerts"]) == 1
        and r["alerts"][0]["channel"] == "notes"
        and len(r["alerts"][0]["text"]) == bb.MAX_ALERT_TEXT
        and r["ack"].get("channel") == "notes",
        f"alerts={[(a['channel'], len(a['text'])) for a in r['alerts']]} ack={r['ack']}",
    ),
    lambda root, r: (
        len(r["alerts"]) == 1
        and r["alerts"][0]["channel"] == "handoff.ux"
        and r["alerts"][0]["text"] == r["text"]
        and bb.doctor(str(root))["checks"]["drift"]["in_sync"] is True,
        f"alerts={[(a['channel'], len(a['text'])) for a in r['alerts']]} drift={bb.doctor(str(root))['checks']['drift']['in_sync']}",
    ),
    lambda root, r: (
        len(r["alerts"]) == 1
        and r["first"].get("ok") is True
        and r["second"].get("duplicate") is True
        and r["alerts"][0]["channel"] == "handoff.ux"
        and len(r["alerts"][0]["text"]) == 300,
        f"alerts={[(a['channel'], len(a['text'])) for a in r['alerts']]} first={r['first']} second={r['second']}",
    ),
    lambda root, r: (
        len(r["alerts"]) == 1
        and r["alerts"][0]["channel"] == "handoff.ux"
        and r["alerts"][0]["text"].startswith("story.1: ")
        and len(r["alerts"][0]["text"]) == len("story.1: ") + 450
        and r["ack"].get("ok") is True
        and r["blank"].get("ok") is False
        and r["delta"] == 0,
        f"alerts={[(a['channel'], len(a['text'])) for a in r['alerts']]} blank={r['blank']} delta={r['delta']}",
    ),
    lambda root, r: (
        len(r["alerts"]) == 2
        and r["alerts"][0]["channel"] == "handoff.ux"
        and r["alerts"][1]["channel"] == "handoff.ux"
        and len(r["alerts"][0]["text"]) == bb.MAX_HANDOFF_TEXT
        and r["alerts"][0]["text"] == r["alerts"][1]["text"]
        and len(r["entries"]) == 2
        and all(e.get("channel") == "handoff.ux"
                and len(e.get("text", "")) == bb.MAX_HANDOFF_TEXT
                for e in r["entries"]),
        f"alerts={[(a['channel'], len(a['text'])) for a in r['alerts']]} entries={[(e.get('channel'), len(e.get('text', ''))) for e in r['entries']]}",
    ),
)

def _replay_action(root):
    text = "E" * 450
    bb.post_alert(str(root), " handoff.ux ", "handoff", text)
    bb.rebuild(str(root))
    return {"text": text, "alerts": _alerts(root)}


ACTIONS = (
    (_empty, _padded_handoff_300),
    (_empty, _padded_handoff_1200),
    (_empty, _ws_channel),
    (_empty, _padded_notes),
    (_empty, _replay_action),
    (_empty, _dedup_spellings),
    (_empty, _preserved_real),
    (_empty, _oversize_spellings),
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
    print(f"alert_channel_text_budget_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
