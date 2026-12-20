#!/usr/bin/env python3
"""bench_retire_reason_normalization — does a retirement reason normalize like the write plane?

    python3 scripts/bench/bench_retire_reason_normalization.py --samples docs/experiments/E-406/raw/samples.jsonl
    python3 scripts/bench/bench_retire_reason_normalization.py --broken   # rule-7 control

Probes:
  1. retiring with a padded reason trims it in the ack, the retire event, the retired marker and the session retired alert text with a single-space separator
  2. retiring with a whitespace-only reason acts like an omitted reason and stores an empty reason in the ack, event and marker with no reason suffix in the announcement
  3. retiring with an over-long padded reason stores the first MAX_ALERT_TEXT characters of the trimmed reason in the ack, event and marker
  4. retiring an alert id with a padded reason appends that single retire event with the trimmed reason and stores it on the alert marker
  5. repeating retirement with a padded reason returns duplicate true with the normalized reason in the ack, appends no event and keeps the original marker reason
  6. retiring a source key cited by two waiting handoff signals stores the trimmed reason on the base event, expands alert markers with retired with the key and reports signals 2
  7. retiring with reason None normalizes to an empty reason in the ack, event and marker and omits the announcement reason suffix
  8. preserved invariant: an exact reason is stored and echoed unchanged, omitting the reason stores an empty reason, retiring a key clears hot focus and marks the key retired, retiring a channel withdraws its subscriptions, and a snapshot rebuild keeps event entries and doctor drift in sync

`--broken` restores the pre-fix raw-capped reason, so padded and blank reasons
keep their whitespace and None becomes the string "None".

The metric is `retire_reason_normalization_accuracy`.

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

THRESHOLD = "retire_reason_normalization_accuracy == 1.0"

CAP = bb.MAX_ALERT_TEXT

PROBE_NAMES = (
    "retiring with a padded reason trims it in the ack, the retire event, the retired marker and the session retired alert text with a single-space separator",
    "retiring with a whitespace-only reason acts like an omitted reason and stores an empty reason in the ack, event and marker with no reason suffix in the announcement",
    "retiring with an over-long padded reason stores the first MAX_ALERT_TEXT characters of the trimmed reason in the ack, event and marker",
    "retiring an alert id with a padded reason appends that single retire event with the trimmed reason and stores it on the alert marker",
    "repeating retirement with a padded reason returns duplicate true with the normalized reason in the ack, appends no event and keeps the original marker reason",
    "retiring a source key cited by two waiting handoff signals stores the trimmed reason on the base event, expands alert markers with retired with the key and reports signals 2",
    "retiring with reason None normalizes to an empty reason in the ack, event and marker and omits the announcement reason suffix",
    "preserved invariant: an exact reason is stored and echoed unchanged, omitting the reason stores an empty reason, retiring a key clears hot focus and marks the key retired, retiring a channel withdraws its subscriptions, and a snapshot rebuild keeps event entries and doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        bb._normalized_retire_reason = lambda reason: str(reason)[:bb.MAX_ALERT_TEXT]


def _events(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _retire_events(root) -> list[dict]:
    return [e for e in _events(root) if e.get("event") == "retire"]


def _retired_alerts(root) -> list[dict]:
    return [a for a in bb.read_board(str(root))["alerts"]
            if a.get("kind") == "retired"]


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retire-reason-"))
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


def _key(root):
    bb.write_key(str(root), "k", "v")


def _alert(root):
    bb.post_alert(str(root), "notes", "info", "hi")


def _duplicate(root):
    bb.write_key(str(root), "k", "v")
    bb.retire(str(root), "k", reason="original")


def _source_handoffs(root):
    bb.post_handoff(str(root), "ux", "a", "one")
    bb.post_handoff(str(root), "dev", "a", "two")


def _empty(root):
    return None


def _a1(root):
    out = bb.retire(str(root), "k", reason="  superseded  ")
    return {"out": out, "events": _retire_events(root),
            "marker": bb.retired_map(str(root)).get("k"),
            "alerts": _retired_alerts(root)}


def _a2(root):
    out = bb.retire(str(root), "k", reason="   ")
    return {"out": out, "events": _retire_events(root),
            "marker": bb.retired_map(str(root)).get("k"),
            "alerts": _retired_alerts(root)}


def _a3(root):
    long_reason = "  " + "z" * (CAP + 30) + "  "
    out = bb.retire(str(root), "k", reason=long_reason)
    return {"cap": CAP, "out": out, "events": _retire_events(root),
            "marker": bb.retired_map(str(root)).get("k"),
            "alerts": _retired_alerts(root)}


def _a4(root):
    aid = bb.read_board(str(root))["alerts"][0]["id"]
    out = bb.retire(str(root), aid, reason="  withdrawn  ")
    return {"aid": aid, "out": out, "events": _retire_events(root),
            "marker": bb.retired_map(str(root)).get(aid)}


def _a5(root):
    before_events = len(_events(root))
    before_marker = bb.retired_map(str(root)).get("k")
    out = bb.retire(str(root), "k", reason="  again  ")
    return {"out": out, "before_events": before_events,
            "after_events": len(_events(root)),
            "before_marker": before_marker,
            "marker": bb.retired_map(str(root)).get("k"),
            "alerts": _retired_alerts(root)}


def _a6(root):
    out = bb.retire(str(root), "a", reason="  superseded by b  ")
    events = _retire_events(root)
    return {"out": out, "events": events, "markers": bb.retired_map(str(root)),
            "ux": bb.pending_handoffs(str(root), "ux"),
            "dev": bb.pending_handoffs(str(root), "dev")}


def _a7(root):
    out = bb.retire(str(root), "k", reason=None)
    return {"out": out, "events": _retire_events(root),
            "marker": bb.retired_map(str(root)).get("k"),
            "alerts": _retired_alerts(root)}


def _a8(root):
    bb.write_key(str(root), "h", "hv")
    bb.write_key(str(root), "k", "v")
    bb.set_hot(str(root), "h")
    bb.subscribe(str(root), "w", "k*", channel="notes")
    out_hot = bb.retire(str(root), "h", reason="done")
    hot_after = bb.read_board(str(root)).get("hot")
    out_key = bb.retire(str(root), "k")
    out_chan = bb.retire(str(root), "notes", reason="closed")
    markers = bb.retired_map(str(root))
    board = bb.read_board(str(root))
    events_before = len(_events(root))
    bb.rebuild(str(root))
    events_after = len(_events(root))
    return {"out_hot": out_hot, "out_key": out_key, "out_chan": out_chan,
            "hot_after": hot_after, "markers": markers,
            "subscriptions": board.get("subscriptions"),
            "events_before": events_before, "events_after": events_after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        r["out"].get("reason") == "superseded"
        and len(r["events"]) == 1
        and r["events"][0].get("target") == "k"
        and r["events"][0].get("reason") == "superseded"
        and r["marker"] == {"reason": "superseded", "ts": r["marker"]["ts"]}
        and len(r["alerts"]) == 1
        and r["alerts"][0]["text"]
        == "retired 'k' — 0 waiting signal(s) no longer apply: superseded",
        f"out={r['out']} events={r['events']} marker={r['marker']} alerts={r['alerts']}",
    ),
    lambda root, r: (
        r["out"].get("reason") == ""
        and len(r["events"]) == 1
        and r["events"][0].get("reason") == ""
        and r["marker"] == {"reason": "", "ts": r["marker"]["ts"]}
        and len(r["alerts"]) == 1
        and r["alerts"][0]["text"]
        == "retired 'k' — 0 waiting signal(s) no longer apply",
        f"out={r['out']} events={r['events']} marker={r['marker']} alerts={r['alerts']}",
    ),
    lambda root, r: (
        r["out"].get("reason") == "z" * r["cap"]
        and len(r["events"]) == 1
        and r["events"][0].get("reason") == "z" * r["cap"]
        and r["marker"] == {"reason": "z" * r["cap"], "ts": r["marker"]["ts"]}
        and len(r["alerts"]) == 1
        and r["alerts"][0]["text"].startswith(
            "retired 'k' — 0 waiting signal(s) no longer apply: z")
        and ":  " not in r["alerts"][0]["text"],
        f"out={r['out']} events={r['events']} marker={r['marker']} alerts={r['alerts']}",
    ),
    lambda root, r: (
        r["out"].get("target") == r["aid"]
        and r["out"].get("reason") == "withdrawn"
        and len(r["events"]) == 1
        and r["events"][0].get("target") == r["aid"]
        and r["events"][0].get("reason") == "withdrawn"
        and r["marker"] == {"reason": "withdrawn", "ts": r["marker"]["ts"]},
        f"out={r['out']} events={r['events']} marker={r['marker']}",
    ),
    lambda root, r: (
        r["out"].get("duplicate") is True
        and r["out"].get("reason") == "again"
        and r["out"].get("signals") == 0
        and r["after_events"] == r["before_events"]
        and r["marker"] == r["before_marker"] == {
            "reason": "original", "ts": r["before_marker"]["ts"]}
        and len(r["alerts"]) == 1
        and r["alerts"][0]["text"]
        == "retired 'k' — 0 waiting signal(s) no longer apply: original",
        f"out={r['out']} before_events={r['before_events']} after_events={r['after_events']} before_marker={r['before_marker']} marker={r['marker']} alerts={r['alerts']}",
    ),
    lambda root, r: (
        r["out"].get("reason") == "superseded by b"
        and r["out"].get("signals") == 2
        and len(r["events"]) == 3
        and [e for e in r["events"] if e.get("target") == "a"]
        and [e for e in r["events"] if e.get("target") == "a"][0].get("reason")
        == "superseded by b"
        and len([e for e in r["events"] if e.get("target") != "a"
                 and e.get("reason") == "retired with a"]) == 2
        and r["markers"].get("a", {}).get("reason") == "superseded by b"
        and all(m.get("reason") == "retired with a"
                for k, m in r["markers"].items() if k != "a")
        and r["ux"] == [] and r["dev"] == [],
        f"out={r['out']} events={r['events']} markers={r['markers']} ux={r['ux']} dev={r['dev']}",
    ),
    lambda root, r: (
        r["out"].get("reason") == ""
        and len(r["events"]) == 1
        and r["events"][0].get("reason") == ""
        and r["marker"] == {"reason": "", "ts": r["marker"]["ts"]}
        and len(r["alerts"]) == 1
        and r["alerts"][0]["text"]
        == "retired 'k' — 0 waiting signal(s) no longer apply"
        and "None" not in r["alerts"][0]["text"],
        f"out={r['out']} events={r['events']} marker={r['marker']} alerts={r['alerts']}",
    ),
    lambda root, r: (
        r["out_hot"].get("reason") == "done"
        and r["markers"].get("h", {}).get("reason") == "done"
        and r["hot_after"] is None
        and r["out_key"].get("reason") == ""
        and r["markers"].get("k", {}).get("reason") == ""
        and r["out_chan"].get("reason") == "closed"
        and r["markers"].get("notes", {}).get("reason") == "closed"
        and r["subscriptions"] == []
        and r["events_before"] == r["events_after"]
        and r["drift"] is True,
        f"out_hot={r['out_hot']} hot_after={r['hot_after']} out_key={r['out_key']} out_chan={r['out_chan']} markers={r['markers']} subs={r['subscriptions']} events={r['events_before']}/{r['events_after']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_key, _a1),
    (_key, _a2),
    (_key, _a3),
    (_alert, _a4),
    (_duplicate, _a5),
    (_source_handoffs, _a6),
    (_key, _a7),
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
    print(f"retire_reason_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
