#!/usr/bin/env python3
"""bench_mirror_refusal_ack — does mirror surface refused heartbeat and handoff acks?

    python3 scripts/bench/bench_mirror_refusal_ack.py --samples docs/experiments/E-432/raw/samples.jsonl
    python3 scripts/bench/bench_mirror_refusal_ack.py --broken   # rule-7 control

Probes:
  1. mirror onto a retired handoff channel returns ok:false with the refusal reason, retired and canonical channel, keeps the heartbeat written and posts no baton
  2. mirror with a refused write_key ack returns ok:false key_written:false with the write reason and never posts the requested handoff
  3. CLI mirror exits non-zero on a refused handoff and exits zero on a successful handoff
  4. duplicate baton dedup stays a successful ok:true ack with handed_off:false dedup:true and no extra alert
  5. disabled mirror stays a skipped ok:true ack and a heartbeat-only mirror stays ok:true handed_off:false
  6. a retired source run key is reasserted by the heartbeat and its handoff still posts
  7. empty key and missing root stay fail-open ok:false acks without raising
  8. preserved invariant: a fresh handoff returns ok:true handed_off:true dedup:false and writes the heartbeat and pending signal

`--broken` restores the pre-fix ack handling that treated every board ack as
success: refused handoffs and refused heartbeat writes returned ok:true (or
still posted the baton).

The metric is `mirror_refusal_ack_accuracy`.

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

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402
from modules import mirror as mir  # noqa: E402

THRESHOLD = "mirror_refusal_ack_accuracy == 1.0"

PROBE_NAMES = (
    "mirror onto a retired handoff channel returns ok:false with the refusal reason, retired and canonical channel, keeps the heartbeat written and posts no baton",
    "mirror with a refused write_key ack returns ok:false key_written:false with the write reason and never posts the requested handoff",
    "CLI mirror exits non-zero on a refused handoff and exits zero on a successful handoff",
    "duplicate baton dedup stays a successful ok:true ack with handed_off:false dedup:true and no extra alert",
    "disabled mirror stays a skipped ok:true ack and a heartbeat-only mirror stays ok:true handed_off:false",
    "a retired source run key is reasserted by the heartbeat and its handoff still posts",
    "empty key and missing root stay fail-open ok:false acks without raising",
    "preserved invariant: a fresh handoff returns ok:true handed_off:true dedup:false and writes the heartbeat and pending signal",
)

_BROKEN = False

_ORIG_ACKED = mir._acked


def _install_control():
    if _BROKEN:
        mir._acked = lambda ack: True
    else:
        mir._acked = _ORIG_ACKED


_CLI = None


def _cli():
    global _CLI
    if _CLI is None:
        spec = importlib.util.spec_from_file_location(
            "bench_e432_blackboard_cli", ROOT / "hooks" / "scripts" / "blackboard.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CLI = mod
    return _CLI


def _cli_run(root, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = _cli().main(
            ["mirror", "--key", argv[0], "--value", argv[1],
             *argv[2:], "--project-root", str(root)])
    return rc, json.loads(buf.getvalue().strip() or "{}")


def _probe(name: str, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="mirror-refusal-"))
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
    bb.retire(str(root), "HANDOFF.DEV", reason="closed")
    ack = mir.mirror(str(root), "E-1", "done", to=" DEV ", note="pickup")
    board = bb.read_board(str(root))
    alerts = board.get("alerts") or []
    return {"ack": ack, "keys": board.get("keys") or {},
            "handoff_alerts": [a for a in alerts if a.get("kind") == "handoff"],
            "pending": bb.pending_handoffs(str(root), "dev")}


def _a2(root):
    seen = {"post_calls": 0}
    original_write = bb.write_key
    original_post = bb.post_handoff

    def refused_write(*args, **kwargs):
        return {"ok": False, "error": "lock timeout"}

    def tracked_post(*args, **kwargs):
        seen["post_calls"] += 1
        return original_post(*args, **kwargs)

    bb.write_key = refused_write
    bb.post_handoff = tracked_post
    try:
        ack = mir.mirror(str(root), "E-2", "done", to="dev", note="pickup")
    finally:
        bb.write_key = original_write
        bb.post_handoff = original_post
    board = bb.read_board(str(root))
    return {"ack": ack, "post_calls": seen["post_calls"],
            "keys": board.get("keys") or {},
            "alerts": board.get("alerts") or []}


def _a3(root):
    retired = root / "retired"
    retired.mkdir()
    bb.retire(str(retired), "handoff.dev", reason="closed")
    rc_bad, out_bad = _cli_run(retired, "E-3", "done", "--to", "dev", "--note", "x")
    fresh = root / "fresh"
    fresh.mkdir()
    rc_ok, out_ok = _cli_run(fresh, "E-4", "done", "--to", "dev", "--note", "x")
    return {"rc_bad": rc_bad, "out_bad": out_bad,
            "rc_ok": rc_ok, "out_ok": out_ok}


def _a4(root):
    first = mir.mirror(str(root), "E-5", "ready", to="dev", note="ctx")
    count_before = len(bb.read_board(str(root)).get("alerts") or [])
    second = mir.mirror(str(root), "E-5", "ready", to="dev", note="ctx")
    board = bb.read_board(str(root))
    return {"first": first, "second": second,
            "alerts_before": count_before,
            "alerts_after": len(board.get("alerts") or []),
            "pending": len(bb.pending_handoffs(str(root), "dev"))}


def _a5(root):
    old = os.environ.get("METODOLOJI_NO_BLACKBOARD")
    os.environ["METODOLOJI_NO_BLACKBOARD"] = "1"
    try:
        disabled = mir.mirror(str(root), "E-6", "ready", to="dev", note="ctx")
    finally:
        if old is None:
            os.environ.pop("METODOLOJI_NO_BLACKBOARD", None)
        else:
            os.environ["METODOLOJI_NO_BLACKBOARD"] = old
    only = mir.mirror(str(root), "E-7", "APPROVED")
    return {"disabled": disabled, "only": only,
            "keys": bb.read_board(str(root)).get("keys") or {}}


def _a6(root):
    bb.retire(str(root), "E-8", reason="withdrawn")
    ack = mir.mirror(str(root), "E-8", "done", to="dev", note="pickup")
    board = bb.read_board(str(root))
    return {"ack": ack, "retired": board.get("retired") or {},
            "keys": board.get("keys") or {},
            "pending": bb.pending_handoffs(str(root), "dev")}


def _a7(root):
    empty = mir.mirror(str(root), "  ", "v")
    rootless = mir.mirror(None, "E-9", "v")
    return {"empty": empty, "rootless": rootless}


def _a8(root):
    ack = mir.mirror(str(root), "E-10", "APPROVED", to="check-implementation-readiness",
                     note="see record", sender="research-experiment")
    board = bb.read_board(str(root))
    pending = bb.pending_handoffs(str(root), "check-implementation-readiness")
    return {"ack": ack, "keys": board.get("keys") or {},
            "pending": pending}


CHECKS = (
    lambda r: (
        r["ack"].get("ok") is False
        and r["ack"].get("handed_off") is False
        and r["ack"].get("dedup") is False
        and r["ack"].get("key_written") is True
        and r["ack"].get("retired") is True
        and r["ack"].get("channel") == "handoff.dev"
        and "retired" in str(r["ack"].get("error", ""))
        and "lock" not in str(r["ack"].get("error", ""))
        and (r["keys"].get("E-1") or {}).get("value") == "done"
        and not r["handoff_alerts"] and not r["pending"],
        f"ack={r['ack']} keys={list(r['keys'])} handoff_alerts={len(r['handoff_alerts'])} pending={len(r['pending'])}",
    ),
    lambda r: (
        r["ack"].get("ok") is False
        and r["ack"].get("handed_off") is False
        and r["ack"].get("dedup") is False
        and r["ack"].get("key_written") is False
        and "heartbeat write refused" in str(r["ack"].get("error", ""))
        and "lock timeout" in str(r["ack"].get("error", ""))
        and r["post_calls"] == 0
        and "E-2" not in r["keys"] and not r["alerts"],
        f"ack={r['ack']} post_calls={r['post_calls']} keys={list(r['keys'])} alerts={len(r['alerts'])}",
    ),
    lambda r: (
        r["rc_bad"] != 0 and r["out_bad"].get("ok") is False
        and r["out_bad"].get("handed_off") is False
        and r["out_bad"].get("retired") is True
        and r["out_bad"].get("channel") == "handoff.dev"
        and "retired" in str(r["out_bad"].get("error", ""))
        and r["rc_ok"] == 0 and r["out_ok"].get("ok") is True
        and r["out_ok"].get("handed_off") is True,
        f"bad={(r['rc_bad'], r['out_bad'])} ok={(r['rc_ok'], r['out_ok'])}",
    ),
    lambda r: (
        r["first"].get("ok") is True and r["first"].get("handed_off") is True
        and r["second"].get("ok") is True
        and r["second"].get("handed_off") is False
        and r["second"].get("dedup") is True
        and "error" not in r["second"]
        and r["alerts_after"] == r["alerts_before"] == 1
        and r["pending"] == 1,
        f"first={r['first']} second={r['second']} alerts={r['alerts_before']}->{r['alerts_after']} pending={r['pending']}",
    ),
    lambda r: (
        r["disabled"].get("ok") is True and r["disabled"].get("skipped") is True
        and r["disabled"].get("handed_off") is False
        and "E-6" not in r["keys"]
        and r["only"].get("ok") is True and r["only"].get("handed_off") is False
        and r["only"].get("dedup") is False
        and (r["keys"].get("E-7") or {}).get("value") == "APPROVED",
        f"disabled={r['disabled']} only={r['only']} keys={list(r['keys'])}",
    ),
    lambda r: (
        r["ack"].get("ok") is True and r["ack"].get("handed_off") is True
        and r["ack"].get("dedup") is False
        and "E-8" not in r["retired"]
        and (r["keys"].get("E-8") or {}).get("value") == "done"
        and len(r["pending"]) == 1
        and r["pending"][0].get("channel") == "handoff.dev",
        f"ack={r['ack']} retired={list(r['retired'])} pending={r['pending']}",
    ),
    lambda r: (
        r["empty"].get("ok") is False
        and r["rootless"].get("ok") is False
        and "empty run key" in str(r["empty"].get("error", ""))
        and "no project root" in str(r["rootless"].get("error", "")),
        f"empty={r['empty']} rootless={r['rootless']}",
    ),
    lambda r: (
        r["ack"].get("ok") is True and r["ack"].get("handed_off") is True
        and r["ack"].get("dedup") is False
        and r["ack"].get("key") == "E-10"
        and r["ack"].get("stage") == "experiment"
        and (r["keys"].get("E-10") or {}).get("value") == "APPROVED"
        and len(r["pending"]) == 1
        and r["pending"][0].get("channel") == "handoff.check-implementation-readiness"
        and r["pending"][0].get("skill") == "check-implementation-readiness",
        f"ack={r['ack']} keys={list(r['keys'])} pending={r['pending']}",
    ),
)

ACTIONS = (_a1, _a2, _a3, _a4, _a5, _a6, _a7, _a8)


def _restore():
    mir._acked = _ORIG_ACKED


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
        _restore()
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"mirror_refusal_ack_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
