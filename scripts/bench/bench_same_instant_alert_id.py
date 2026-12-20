#!/usr/bin/env python3
"""bench_same_instant_alert_id — do alerts posted in one instant get distinct ids?

    python3 scripts/bench/bench_same_instant_alert_id.py --samples docs/experiments/E-388/raw/samples.jsonl
    python3 scripts/bench/bench_same_instant_alert_id.py --broken   # rule-7 control

Probes:
  1. two post_alert calls at the same frozen instant return distinct ids and produce two alerts
  2. two handoff posts at the same frozen instant keep two distinct alerts with distinct ids and both stay pending
  3. replace_handoff targeting the second signal edits only that alert and leaves the first signal text untouched
  4. retiring the second alert by id withdraws only that alert while the first remains pending and unretired
  5. consuming the channel returns both alerts once and a second consume returns none
  6. rebuilding from the event log after same-instant alerts preserves distinct ids, texts and pending order with doctor drift in sync
  7. preserved invariant: alerts posted at distinct times keep the m<ms> base id, retire by id still targets the single alert and repeated retire stays a no-op
  8. preserved invariant: blank alert text and retired channels are still refused without events, same-instant handoff witnesses stay keyed per signal, and routed subscription alerts keep distinct ids

`--broken` disables same-instant id disambiguation so colliding alerts share
the base id, as the pre-fix path did.

The metric is `same_instant_alert_id_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402

THRESHOLD = "same_instant_alert_id_accuracy == 1.0"
FIXED = 1_800_000_000.0

PROBE_NAMES = (
    "two post_alert calls at the same frozen instant return distinct ids and produce two alerts",
    "two handoff posts at the same frozen instant keep two distinct alerts with distinct ids and both stay pending",
    "replace_handoff targeting the second signal edits only that alert and leaves the first signal text untouched",
    "retiring the second alert by id withdraws only that alert while the first remains pending and unretired",
    "consuming the channel returns both alerts once and a second consume returns none",
    "rebuilding from the event log after same-instant alerts preserves distinct ids, texts and pending order with doctor drift in sync",
    "preserved invariant: alerts posted at distinct times keep the m<ms> base id, retire by id still targets the single alert and repeated retire stays a no-op",
    "preserved invariant: blank alert text and retired channels are still refused without events, same-instant handoff witnesses stay keyed per signal, and routed subscription alerts keep distinct ids",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="same-instant-alert-id-"))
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


def _at_fixed(fn):
    original = bb.time.time
    bb.time.time = lambda: FIXED
    try:
        return fn()
    finally:
        bb.time.time = original


def _with_keys(root):
    bb.write_key(str(root), "a", "x")
    bb.write_key(str(root), "b", "x")


def _git_repo(root):
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@e.invalid",
         "-c", "user.name=t", "commit", "-q", "-m", "base"], check=True,
        stdin=subprocess.DEVNULL)


def _with_frozen_handoffs(root):
    def setup():
        _with_keys(root)
        return (bb.post_handoff(str(root), "ux", "a", "one"),
                bb.post_handoff(str(root), "ux", "b", "two"))
    a, b = _at_fixed(setup)
    return a, b


def _two_post_alerts(root):
    def post():
        a = bb.post_alert(str(root), "session", "info", "one")
        b = bb.post_alert(str(root), "session", "info", "two")
        return a, b
    a, b = _at_fixed(post)
    alerts = [(x.get("id"), x.get("text"))
              for x in bb.read_board(str(root))["alerts"]]
    return {"a": a, "b": b, "alerts": alerts}


def _two_handoffs(root):
    def post():
        a = bb.post_handoff(str(root), "ux", "a", "one")
        b = bb.post_handoff(str(root), "ux", "b", "two")
        return a, b
    a, b = _at_fixed(post)
    alerts = [(x.get("id"), x.get("text"))
              for x in bb.read_board(str(root))["alerts"]]
    pending = [x["text"] for x in bb.pending_handoffs(str(root), "ux")]
    return {"a": a, "b": b, "alerts": alerts, "pending": pending}


def _replace_second(root):
    _with_frozen_handoffs(root)
    def edit():
        ack = bb.replace_handoff(str(root), "ux", "b", "two-fixed")
        alerts = [(x.get("id"), x.get("text"))
                  for x in bb.read_board(str(root))["alerts"]]
        return ack, alerts
    ack, alerts = _at_fixed(edit)
    return {"ack": ack, "alerts": alerts}


def _retire_second(root):
    _a, b = _with_frozen_handoffs(root)
    def retire():
        ack = bb.retire(str(root), b["id"], reason="done")
        pending = [x["text"] for x in bb.pending_handoffs(str(root), "ux")]
        live = [x["text"] for x in bb.pending_alerts(str(root), "handoff.ux")]
        markers = sorted(bb.retired_map(str(root)))
        return ack, pending, live, markers
    ack, pending, live, markers = _at_fixed(retire)
    return {"ack": ack, "second_id": b["id"], "pending": pending,
            "live": live, "markers": markers}


def _consume_twice(root):
    _with_frozen_handoffs(root)
    def consume():
        first = [x["text"] for x in bb.consume_alerts(str(root), "handoff.ux")]
        second = bb.consume_alerts(str(root), "handoff.ux")
        return first, second
    first, second = _at_fixed(consume)
    return {"first": first, "second": second}


def _frozen_then_rebuild(root):
    _with_frozen_handoffs(root)
    def rebuild():
        before = [(x.get("id"), x.get("text"))
                  for x in bb.read_board(str(root))["alerts"]]
        bb.rebuild(str(root))
        after = [(x.get("id"), x.get("text"))
                 for x in bb.read_board(str(root))["alerts"]]
        pending = [x["text"] for x in bb.pending_handoffs(str(root), "ux")]
        drift = bb.doctor(str(root))["checks"]["drift"]["in_sync"]
        return before, after, pending, drift
    before, after, pending, drift = _at_fixed(rebuild)
    return {"before": before, "after": after, "pending": pending,
            "drift": drift}


def _distinct_instants(root):
    original = bb.time.time
    try:
        bb.time.time = lambda: FIXED
        a = bb.post_alert(str(root), "session", "info", "first")
        bb.time.time = lambda: FIXED + 0.123
        b = bb.post_alert(str(root), "session", "info", "second")
        mark = _events(str(root))
        bb.retire(str(root), b["id"], reason="done")
        retired_delta = _events(str(root)) - mark
        mark = _events(str(root))
        again = bb.retire(str(root), b["id"], reason="done again")
        repeat_delta = _events(str(root)) - mark
        live = [x["text"] for x in bb.pending_alerts(str(root), "session")
                if x.get("kind") == "info"]
        return {"a": a, "b": b, "retired_delta": retired_delta,
                "again": again, "repeat_delta": repeat_delta, "live": live}
    finally:
        bb.time.time = original


def _refusals_witness_routed(root):
    _git_repo(root)
    _with_keys(root)
    def body():
        mark = _events(str(root))
        blank = bb.post_alert(str(root), "session", "info", "   ")
        blank_delta = _events(str(root)) - mark
        first = bb.post_handoff(str(root), "ux", "a", "one")
        second = bb.post_handoff(str(root), "ux", "b", "two")
        witnesses = sorted(k for k in bb.witness_map(str(root))
                           if k.startswith("m"))
        bb.retire(str(root), "handoff.blocked", reason="done")
        mark = _events(str(root))
        refused = bb.post_alert(str(root), "handoff.blocked", "handoff",
                                "a: nope")
        refused_delta = _events(str(root)) - mark
        bb.subscribe(str(root), "w", "k*", channel="notes")
        bb.write_key(str(root), "k1", "v1")
        bb.write_key(str(root), "k2", "v2")
        routed = sorted(x.get("id") for x in bb.pending_alerts(str(root), "notes"))
        return {"blank": blank, "blank_delta": blank_delta,
                "first_id": first.get("id"), "second_id": second.get("id"),
                "witnesses": witnesses, "refused": refused,
                "refused_delta": refused_delta, "routed": routed}
    return _at_fixed(body)


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _with_keys, _two_post_alerts,
               lambda r, res: (res["a"].get("ok") is True and res["b"].get("ok") is True
                               and res["a"].get("id") != res["b"].get("id")
                               and len(res["alerts"]) == 2
                               and len({i for i, _ in res["alerts"]}) == 2,
                               f"ids={res['a'].get('id')!r},{res['b'].get('id')!r} "
                               f"alerts={len(res['alerts'])}")),
        _probe(PROBE_NAMES[1], _with_keys, _two_handoffs,
               lambda r, res: (res["a"].get("id") != res["b"].get("id")
                               and len(res["alerts"]) == 2
                               and len({i for i, _ in res["alerts"]}) == 2
                               and res["pending"] == ["a: one", "b: two"],
                               f"ids={res['a'].get('id')!r},{res['b'].get('id')!r} "
                               f"pending={res['pending']!r}")),
        _probe(PROBE_NAMES[2], _with_keys, _replace_second,
               lambda r, res: (res["ack"].get("ok") is True
                               and res["ack"].get("count") == 1
                               and [t for _, t in res["alerts"]] ==
                               ["a: one", "b: two-fixed"],
                               f"texts={[t for _, t in res['alerts']]!r}")),
        _probe(PROBE_NAMES[3], _with_keys, _retire_second,
               lambda r, res: (res["ack"].get("ok") is True
                               and res["pending"] == ["a: one"]
                               and res["live"] == ["a: one"]
                               and res["second_id"] in res["markers"],
                               f"pending={res['pending']!r} markers={res['markers']!r}")),
        _probe(PROBE_NAMES[4], _with_keys, _consume_twice,
               lambda r, res: (res["first"] == ["a: one", "b: two"]
                               and res["second"] == [],
                               f"first={res['first']!r} second={res['second']!r}")),
        _probe(PROBE_NAMES[5], _with_keys, _frozen_then_rebuild,
               lambda r, res: (res["before"] == res["after"]
                               and len(res["before"]) == 2
                               and len({i for i, _ in res["before"]}) == 2
                               and res["pending"] == ["a: one", "b: two"]
                               and res["drift"] is True,
                               f"before={res['before']!r} drift={res['drift']!r}")),
        _probe(PROBE_NAMES[6], lambda r: None, _distinct_instants,
               lambda r, res: (res["a"].get("id") == "m1800000000000"
                               and res["b"].get("id") == "m1800000000123"
                               and res["retired_delta"] >= 1
                               and res["repeat_delta"] == 0
                               and res["live"] == ["first"]
                               and res["again"].get("duplicate") is True,
                               f"ids={res['a'].get('id')!r},{res['b'].get('id')!r} "
                               f"live={res['live']!r} repeat={res['repeat_delta']}")),
        _probe(PROBE_NAMES[7], lambda r: None, _refusals_witness_routed,
               lambda r, res: (res["blank"].get("ok") is False
                               and res["blank_delta"] == 0
                               and res["refused"].get("ok") is False
                               and res["refused"].get("retired") is True
                               and res["refused_delta"] == 0
                               and res["first_id"] != res["second_id"]
                               and res["witnesses"] == [res["first_id"], res["second_id"]]
                               and len(res["routed"]) == 2
                               and len(set(res["routed"])) == 2,
                               f"witnesses={len(res['witnesses'])} "
                               f"routed={res['routed']!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: same-instant alerts share the base id")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_unique = bb._unique_alert_id
    if _BROKEN:
        bb._unique_alert_id = lambda board, base: base
    try:
        results = _probes()
    finally:
        bb._unique_alert_id = original_unique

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
    print(f"same_instant_alert_id_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
