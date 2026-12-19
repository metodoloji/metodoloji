#!/usr/bin/env python3
"""bench_post_retired_channel — can an alert be posted to a retired channel?

    python3 scripts/bench/bench_post_retired_channel.py --samples docs/experiments/E-355/raw/samples.jsonl
    python3 scripts/bench/bench_post_retired_channel.py --broken   # rule-7 control

Probes:
  1. post_alert to a retired channel is refused
  2. a refused post adds no alert to the board
  3. post_handoff to a retired handoff channel is refused
  4. a refused handoff adds no alert
  5. preserved invariant: post_alert to an active channel still posts
  6. preserved invariant: post_handoff to an active channel still posts
  7. preserved invariant: retiring an alert by id does not block posting to its channel
  8. preserved invariant: an unrelated retired key does not block posting to an active channel

`--broken` disables the retired-channel guard (the pre-fix path), so the alert
lands on the board and is hidden by every reader.

The metric is `post_retired_channel_accuracy`.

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

THRESHOLD = "post_retired_channel_accuracy == 1.0"

PROBE_NAMES = (
    "post_alert to a retired channel is refused",
    "a refused post adds no alert to the board",
    "post_handoff to a retired handoff channel is refused",
    "a refused handoff adds no alert",
    "preserved invariant: post_alert to an active channel still posts",
    "preserved invariant: post_handoff to an active channel still posts",
    "preserved invariant: retiring an alert by id does not block posting to its channel",
    "preserved invariant: an unrelated retired key does not block posting to an active channel",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="post-retired-channel-"))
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


def _retired_stop(root):
    bb.retire(str(root), "stop", reason="done")


def _retired_handoff(root):
    bb.write_key(str(root), "E-901", "live", type_="state")
    bb.retire(str(root), "handoff.code-review", reason="closed")


def _active(root):
    bb.write_key(str(root), "E-901", "live", type_="state")


def _retired_alert_id(root):
    bb.post_alert(str(root), "stop", "info", "old")
    aid = [a["id"] for a in bb.read_board(str(root))["alerts"]
           if a["channel"] == "stop"][0]
    bb.retire(str(root), aid, reason="done")


def _unrelated_retired(root):
    bb.write_key(str(root), "E-900", "old", type_="state")
    bb.retire(str(root), "E-900", reason="superseded")


def _notify(root):
    return bb.post_alert(str(root), "stop", "info", "note")


def _handoff(root):
    return bb.post_handoff(str(root), "code-review", "E-901", "note")


def _check_refused(root, result):
    ok = (result.get("ok") is False and result.get("retired") is True
          and "retired" in str(result.get("error", "")).lower())
    return ok, f"ack={result!r}"


def _check_no_alert(root, channel):
    alerts = [a for a in bb.read_board(str(root))["alerts"]
              if a.get("channel") == channel]
    return alerts == [], f"alerts={len(alerts)}"


def _check_posted(root, channel, text="note"):
    events = [a for a in bb.read_board(str(root))["alerts"]
              if a.get("channel") == channel and a.get("text") == text]
    ok = len(events) == 1 and len(bb.pending_alerts(str(root), channel)) == 1
    return ok, f"alerts={len(events)}"


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_stop, _notify, _check_refused),
        _probe(PROBE_NAMES[1], _retired_stop, _notify,
               lambda r, res: _check_no_alert(r, "stop")),
        _probe(PROBE_NAMES[2], _retired_handoff, _handoff, _check_refused),
        _probe(PROBE_NAMES[3], _retired_handoff, _handoff,
               lambda r, res: _check_no_alert(r, "handoff.code-review")),
        _probe(PROBE_NAMES[4], _active, _notify,
               lambda r, res: _check_posted(r, "stop")),
        _probe(PROBE_NAMES[5], _active, _handoff,
               lambda r, res: _check_posted(r, "handoff.code-review",
                                            "E-901: note")),
        _probe(PROBE_NAMES[6], _retired_alert_id, _notify,
               lambda r, res: _check_posted(r, "stop")),
        _probe(PROBE_NAMES[7], _unrelated_retired, _notify,
               lambda r, res: _check_posted(r, "stop")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: disable the retired-channel guard")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = bb._alert_channel_allowed
    if _BROKEN:
        bb._alert_channel_allowed = lambda board, channel: True
    try:
        results = _probes()
    finally:
        bb._alert_channel_allowed = original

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
    print(f"post_retired_channel_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
