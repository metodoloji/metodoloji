#!/usr/bin/env python3
"""bench_handoff_channel_case_canonicalization — do handoff.<skill> channels canonicalize case?

    python3 scripts/bench/bench_handoff_channel_case_canonicalization.py --samples docs/experiments/E-431/raw/samples.jsonl
    python3 scripts/bench/bench_handoff_channel_case_canonicalization.py --broken   # rule-7 control

Probes:
  1. post_alert on mixed-case handoff channels stores the canonical lowercase channel, reports it in the ack and keeps MAX_HANDOFF_TEXT instead of MAX_ALERT_TEXT
  2. post_handoff and replace_handoff with mixed-case downstream skill names write and edit the canonical channel, preserving the alert id and ts
  3. pending_alerts, consume_alerts and the CLI alerts and consume commands select canonical handoff channels from mixed-case padded spellings
  4. retire with a mixed-case handoff channel withdraws the signal, writes the canonical marker and treats the canonical repeat as a duplicate no-op
  5. subscribe and unsubscribe canonicalize mixed-case handoff subscriptions, route within the handoff budget, and mixed-case posts to a retired handoff channel are refused
  6. mixed-case handoff writes survive rebuild with canonical channels, full text, doctor drift in sync and the consumed ledger tallied to the canonical skill
  7. preserved invariant: non-handoff channels remain case-sensitive and keep the 200-character alert budget while padded lowercase handoffs keep the 1000-character handoff budget
  8. preserved invariant: the lowercase handoff lifecycle (post, peek, channel and freshness readers, consume, chain tally) stays unchanged

`--broken` restores case-preserving channel, skill and retire-target
normalization: mixed-case HANDOFF.* channels are stored verbatim, get the
200-character alert budget and stay hidden from handoff readers.

The metric is `handoff_channel_case_canonicalization_accuracy`.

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

THRESHOLD = "handoff_channel_case_canonicalization_accuracy == 1.0"

PROBE_NAMES = (
    "post_alert on mixed-case handoff channels stores the canonical lowercase channel, reports it in the ack and keeps MAX_HANDOFF_TEXT instead of MAX_ALERT_TEXT",
    "post_handoff and replace_handoff with mixed-case downstream skill names write and edit the canonical channel, preserving the alert id and ts",
    "pending_alerts, consume_alerts and the CLI alerts and consume commands select canonical handoff channels from mixed-case padded spellings",
    "retire with a mixed-case handoff channel withdraws the signal, writes the canonical marker and treats the canonical repeat as a duplicate no-op",
    "subscribe and unsubscribe canonicalize mixed-case handoff subscriptions, route within the handoff budget, and mixed-case posts to a retired handoff channel are refused",
    "mixed-case handoff writes survive rebuild with canonical channels, full text, doctor drift in sync and the consumed ledger tallied to the canonical skill",
    "preserved invariant: non-handoff channels remain case-sensitive and keep the 200-character alert budget while padded lowercase handoffs keep the 1000-character handoff budget",
    "preserved invariant: the lowercase handoff lifecycle (post, peek, channel and freshness readers, consume, chain tally) stays unchanged",
)

_BROKEN = False

_ORIG_CANON_CHANNEL = bb._canonical_channel
_ORIG_NORM_SKILL = bb._normalized_handoff_skill
_ORIG_CANON_RETIRE = bb._canonical_retire_target


def _legacy_channel(value) -> str:
    return str(value if value is not None else "").strip()[:bb.MAX_CHANNEL_LEN]


def _legacy_skill(value) -> str:
    return str(value if value is not None else "").strip()[
        :bb.MAX_CHANNEL_LEN - len("handoff.")]


def _legacy_retire(value) -> str:
    return str(value or "").strip()[:200]


def _install_control():
    if _BROKEN:
        bb._canonical_channel = _legacy_channel
        bb._normalized_handoff_skill = _legacy_skill
        bb._canonical_retire_target = _legacy_retire
    else:
        bb._canonical_channel = _ORIG_CANON_CHANNEL
        bb._normalized_handoff_skill = _ORIG_NORM_SKILL
        bb._canonical_retire_target = _ORIG_CANON_RETIRE


_CLI = None


def _cli():
    global _CLI
    if _CLI is None:
        spec = importlib.util.spec_from_file_location(
            "bench_e431_blackboard_cli", ROOT / "hooks" / "scripts" / "blackboard.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CLI = mod
    return _CLI


def _capture(fn, args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(args)
    return json.loads(buf.getvalue())


def _events(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _alerts(root) -> list[dict]:
    return bb.read_board(str(root))["alerts"]


def _probe(name: str, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="handoff-case-"))
    try:
        result = action(root)
        ok, detail = check(result)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _a1(root):
    text = "A" * 1200
    ack1 = bb.post_alert(str(root), "HANDOFF.DEV", "handoff", text)
    ack2 = bb.post_alert(str(root), "handoff.Dev", "info", text)
    alerts = _alerts(root)
    evs = [e for e in _events(root) if e.get("event") == "alert"]
    return {"ack1": ack1, "ack2": ack2, "alerts": alerts, "events": evs,
            "cap": bb.MAX_HANDOFF_TEXT, "alert_cap": bb.MAX_ALERT_TEXT}


def _a2(root):
    ack = bb.post_handoff(str(root), "DEV", "E-1", "first note")
    before = _alerts(root)
    old = before[0] if before else {}
    replaced = bb.replace_handoff(str(root), "Dev", "E-1", "second note")
    after = _alerts(root)
    edits = [e for e in _events(root) if e.get("event") == "alert-edit"]
    return {"ack": ack, "old": old, "replaced": replaced,
            "after": after, "edits": edits,
            "pending_lower": len(bb.pending_handoffs(str(root), "dev")),
            "pending_upper": len(bb.pending_handoffs(str(root), " DEV "))}


def _a3(root):
    bb.post_alert(str(root), "HANDOFF.DEV", "handoff", "E-2: pickup")
    pending = bb.pending_alerts(str(root), "  HANDOFF.DEV  ")
    alerts_out = _capture(_cli().cmd_alerts, SimpleNamespace(
        project_root=str(root), channel=" Handoff.Dev "))
    taken = bb.consume_alerts(str(root), " HANDOFF.DEV ")
    remaining = _alerts(root)
    bb.post_alert(str(root), "HANDOFF.DEV", "handoff", "E-3: second")
    consumed_out = _capture(_cli().cmd_consume, SimpleNamespace(
        project_root=str(root), channel=" Handoff.Dev "))
    return {"pending": pending, "alerts_out": alerts_out, "taken": taken,
            "remaining": remaining, "consumed_out": consumed_out}


def _a4(root):
    bb.post_handoff(str(root), "dev", "E-4", "pickup")
    marker_before = len(_events(root))
    ack = bb.retire(str(root), " HANDOFF.DEV ", reason="obsolete")
    board = bb.read_board(str(root))
    after_events = len(_events(root))
    pending_after = bb.pending_handoffs(str(root), "dev")
    repeat_start = len(_events(root))
    repeat = bb.retire(str(root), "handoff.dev", reason="obsolete")
    return {"ack": ack, "retired": board.get("retired") or {},
            "pending_after": pending_after, "events_delta": after_events - marker_before,
            "repeat": repeat, "repeat_delta": len(_events(root)) - repeat_start,
            "alerts": board.get("alerts") or []}


def _a5(root):
    sub_root = root / "sub"
    sub_root.mkdir()
    sub = bb.subscribe(str(sub_root), "w", "K*", channel="HANDOFF.DEV")
    long_key = "K" * 200
    bb.write_key(str(sub_root), long_key, "v")
    routed = _alerts(sub_root)
    unsub = bb.unsubscribe(str(sub_root), "w", "K*", channel=" HANDOFF.DEV ")
    ref_root = root / "ref"
    ref_root.mkdir()
    bb.retire(str(ref_root), "HANDOFF.DEV", reason="closed")
    before = len(_events(ref_root))
    refused = bb.post_alert(str(ref_root), "HANDOFF.DEV", "handoff", "E-5: x")
    return {"sub": sub, "routed": routed, "unsub": unsub,
            "expected_route_len": len(f"key '{long_key}' updated (note)"),
            "subs_left": bb.read_board(str(sub_root)).get("subscriptions"),
            "refused": refused,
            "refused_alerts": _alerts(ref_root),
            "refused_delta": len(_events(ref_root)) - before}


def _a6(root):
    text = "F" * 1200
    bb.post_handoff(str(root), "DEV", "E-6", text)
    bb.replace_handoff(str(root), "Dev", "E-6", "G" * 1200)
    live = _alerts(root)
    bb.rebuild(str(root))
    rebuilt = _alerts(root)
    drift = bb.doctor(str(root))["checks"]["drift"]["in_sync"]
    bb.consume_alerts(str(root), "HANDOFF.DEV")
    bb.rebuild(str(root))
    board_after = bb.read_board(str(root))
    return {"live": live, "rebuilt": rebuilt, "drift": drift,
            "alerts_after": board_after.get("alerts"),
            "consumed": board_after.get("consumed"),
            "chain": bb.chain_health(str(root))}


def _a7(root):
    a = bb.post_alert(str(root), "Notes", "info", "N" * 500)
    b = bb.post_alert(str(root), "notes", "info", "n" * 500)
    taken_lower = bb.consume_alerts(str(root), "notes")
    left_after_lower = _alerts(root)
    bb.post_alert(str(root), " handoff.ux ", "handoff", "H" * 1200)
    return {"a": a, "b": b, "taken_lower": taken_lower,
            "left_after_lower": left_after_lower, "all": _alerts(root)}


def _a8(root):
    ack = bb.post_handoff(str(root), "code-review", "story.1-1", "done")
    pending = bb.pending_handoffs(str(root), "code-review")
    channels = bb.pending_handoff_channels(str(root))
    freshness = bb.pending_handoff_freshness(str(root)).get("code-review", {})
    taken = bb.consume_alerts(str(root), "handoff.code-review")
    board = bb.read_board(str(root))
    chain = bb.chain_health(str(root))
    consumed = board.get("consumed") or {}
    return {"ack": ack, "pending": pending, "channels": channels,
            "freshness": freshness, "taken": taken,
            "alerts_after": board.get("alerts"),
            "consumed": consumed, "chain": chain}


CHECKS = (
    lambda r: (
        r["ack1"].get("ok") is True and r["ack1"].get("channel") == "handoff.dev"
        and r["ack2"].get("ok") is True and r["ack2"].get("channel") == "handoff.dev"
        and len(r["alerts"]) == 2
        and all(a.get("channel") == "handoff.dev" for a in r["alerts"])
        and all(len(a.get("text", "")) == r["cap"] for a in r["alerts"])
        and len(r["events"]) == 2
        and all(e.get("channel") == "handoff.dev" for e in r["events"])
        and all(len(e.get("text", "")) == r["cap"] for e in r["events"])
        and r["cap"] > r["alert_cap"],
        f"acks={[r['ack1'].get('channel'), r['ack2'].get('channel')]} "
        f"alerts={[(a.get('channel'), len(a.get('text', ''))) for a in r['alerts']]} "
        f"events={[(e.get('channel'), len(e.get('text', ''))) for e in r['events']]}",
    ),
    lambda r: (
        r["ack"].get("ok") is True and r["ack"].get("channel") == "handoff.dev"
        and r["old"].get("channel") == "handoff.dev"
        and r["old"].get("text") == "E-1: first note"
        and r["replaced"].get("ok") is True and r["replaced"].get("replaced") is True
        and len(r["after"]) == 1
        and r["after"][0].get("channel") == "handoff.dev"
        and r["after"][0].get("text") == "E-1: second note"
        and r["after"][0].get("id") == r["old"].get("id")
        and r["after"][0].get("ts") == r["old"].get("ts")
        and len(r["edits"]) == 1 and r["edits"][0].get("channel") == "handoff.dev"
        and r["pending_lower"] == 1 and r["pending_upper"] == 1,
        f"ack={r['ack']} old={r['old']} replaced={r['replaced']} "
        f"after={r['after']} edits={r['edits']} "
        f"pending={r['pending_lower']}/{r['pending_upper']}",
    ),
    lambda r: (
        len(r["pending"]) == 1 and r["pending"][0].get("channel") == "handoff.dev"
        and r["alerts_out"].get("ok") is True
        and len(r["alerts_out"].get("alerts", [])) == 1
        and r["alerts_out"]["alerts"][0].get("channel") == "handoff.dev"
        and len(r["taken"]) == 1 and r["taken"][0].get("channel") == "handoff.dev"
        and not [a for a in r["remaining"] if a.get("channel") == "handoff.dev"]
        and r["consumed_out"].get("ok") is True
        and r["consumed_out"].get("channel") == "handoff.dev"
        and len(r["consumed_out"].get("alerts", [])) == 1,
        f"pending={r['pending']} alerts_out={r['alerts_out']} taken={r['taken']} "
        f"remaining={r['remaining']} consumed_out={r['consumed_out']}",
    ),
    lambda r: (
        r["ack"].get("ok") is True and r["ack"].get("target") == "handoff.dev"
        and r["ack"].get("signals") == 1
        and "handoff.dev" in r["retired"] and "HANDOFF.DEV" not in r["retired"]
        and r["pending_after"] == []
        and r["events_delta"] >= 1
        and r["repeat"].get("ok") is True and r["repeat"].get("duplicate") is True
        and r["repeat"].get("target") == "handoff.dev"
        and r["repeat_delta"] == 0
        and not any("HANDOFF" in str(a.get("text", "")) for a in r["alerts"]),
        f"ack={r['ack']} retired={list(r['retired'])} "
        f"pending_after={r['pending_after']} repeat={r['repeat']} "
        f"deltas={r['events_delta']}/{r['repeat_delta']}",
    ),
    lambda r: (
        r["sub"].get("ok") is True and r["sub"].get("channel") == "handoff.dev"
        and len(r["routed"]) == 1
        and r["routed"][0].get("channel") == "handoff.dev"
        and len(r["routed"][0].get("text", "")) == r["expected_route_len"]
        and r["expected_route_len"] > bb.MAX_ALERT_TEXT
        and r["unsub"].get("ok") is True and r["unsub"].get("removed") == 1
        and not r["subs_left"]
        and r["refused"].get("ok") is False
        and r["refused"].get("retired") is True
        and not [a for a in r["refused_alerts"]
                 if a.get("kind") == "handoff"]
        and r["refused_delta"] == 0,
        f"sub={r['sub']} routed={[(a.get('channel'), len(a.get('text', ''))) for a in r['routed']]} "
        f"unsub={r['unsub']} subs_left={r['subs_left']} refused={r['refused']} "
        f"refused_alerts={r['refused_alerts']} delta={r['refused_delta']}",
    ),
    lambda r: (
        len(r["live"]) == 1 and r["live"][0].get("channel") == "handoff.dev"
        and len(r["live"][0].get("text", "")) == bb.MAX_HANDOFF_TEXT
        and r["live"] == r["rebuilt"]
        and r["drift"] is True
        and not [a for a in (r["alerts_after"] or [])
                 if a.get("channel") == "handoff.dev"]
        and (r["consumed"] or {}).get("research-experiment", {}).get("dev") == 1
        and r["chain"].get("total_waiting") == 0,
        f"live={[(a.get('channel'), len(a.get('text', ''))) for a in r['live']]} "
        f"rebuilt={[(a.get('channel'), len(a.get('text', ''))) for a in r['rebuilt']]} "
        f"drift={r['drift']} consumed={r['consumed']} "
        f"alerts_after={r['alerts_after']} waiting={r['chain'].get('total_waiting')}",
    ),
    lambda r: (
        r["a"].get("ok") is True and r["a"].get("channel") == "Notes"
        and r["b"].get("ok") is True and r["b"].get("channel") == "notes"
        and len(r["taken_lower"]) == 1
        and r["taken_lower"][0].get("channel") == "notes"
        and len(r["left_after_lower"]) == 1
        and {a.get("channel") for a in r["left_after_lower"]} == {"Notes"}
        and {a.get("channel") for a in r["all"]} == {"Notes", "handoff.ux"}
        and [len(a.get("text", "")) for a in r["all"]
             if a.get("channel") == "Notes"] == [bb.MAX_ALERT_TEXT]
        and [len(a.get("text", "")) for a in r["all"]
             if a.get("channel") == "handoff.ux"] == [bb.MAX_HANDOFF_TEXT],
        f"acks={(r['a'].get('channel'), r['b'].get('channel'))} "
        f"taken_lower={[(a.get('channel'), len(a.get('text', ''))) for a in r['taken_lower']]} "
        f"left={[(a.get('channel'), len(a.get('text', ''))) for a in r['left_after_lower']]} "
        f"all={[(a.get('channel'), len(a.get('text', ''))) for a in r['all']]}",
    ),
    lambda r: (
        r["ack"].get("ok") is True and r["ack"].get("channel") == "handoff.code-review"
        and len(r["pending"]) == 1
        and r["pending"][0].get("skill") == "code-review"
        and r["pending"][0].get("channel") == "handoff.code-review"
        and r["channels"].get("code-review") == 1
        and r["freshness"].get("total") == 1
        and r["freshness"].get("unknown") == 1
        and len(r["taken"]) == 1 and r["taken"][0].get("channel") == "handoff.code-review"
        and not r["alerts_after"]
        and sum(tally.get("code-review", 0)
                for tally in (r["consumed"] or {}).values()) == 1
        and r["chain"].get("total_waiting") == 0,
        f"ack={r['ack']} pending={len(r['pending'])} channels={r['channels']} "
        f"freshness={r['freshness']} taken={len(r['taken'])} "
        f"alerts_after={r['alerts_after']} consumed={r['consumed']} "
        f"waiting={r['chain'].get('total_waiting')}",
    ),
)

ACTIONS = (_a1, _a2, _a3, _a4, _a5, _a6, _a7, _a8)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    try:
        records = [_probe(name, action, check)
                   for name, action, check in zip(PROBE_NAMES, ACTIONS, CHECKS)]
    finally:
        _install_control_restore()
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"handoff_channel_case_canonicalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


def _install_control_restore():
    bb._canonical_channel = _ORIG_CANON_CHANNEL
    bb._normalized_handoff_skill = _ORIG_NORM_SKILL
    bb._canonical_retire_target = _ORIG_CANON_RETIRE


if __name__ == "__main__":
    raise SystemExit(main())
