#!/usr/bin/env python3
"""bench_pending_alerts_retired — do pending alerts exclude retired signals?

    python3 scripts/bench/bench_pending_alerts_retired.py --samples docs/experiments/E-353/raw/samples.jsonl
    python3 scripts/bench/bench_pending_alerts_retired.py --broken   # rule-7 control

Probes:
  1. an alert retired by id is not pending
  2. an alert on a retired channel is not pending
  3. a handoff alert citing a retired key is not pending
  4. preserved invariant: an active alert is still pending
  5. preserved invariant: an unrelated retirement leaves active alerts pending
  6. the CLI alerts command omits a retired alert
  7. preserved invariant: pending_alerts on a missing project stays empty
  8. preserved invariant: consume still clears the channel's alerts

`--broken` restores the raw reader (the pre-fix pending_alerts), so a retired
signal still reads as pending.

The metric is `pending_alerts_retired_accuracy`.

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

THRESHOLD = "pending_alerts_retired_accuracy == 1.0"

PROBE_NAMES = (
    "an alert retired by id is not pending",
    "an alert on a retired channel is not pending",
    "a handoff alert citing a retired key is not pending",
    "preserved invariant: an active alert is still pending",
    "preserved invariant: an unrelated retirement leaves active alerts pending",
    "the CLI alerts command omits a retired alert",
    "preserved invariant: pending_alerts on a missing project stays empty",
    "preserved invariant: consume still clears the channel's alerts",
)

_BROKEN = False


def _raw_pending_alerts(project_root: str, channel: str | None = None) -> list:
    alerts = bb.read_board(project_root)["alerts"]
    if channel:
        return [a for a in alerts if a["channel"] == channel]
    return list(alerts)


def _root() -> pathlib.Path:
    return pathlib.Path(tempfile.mkdtemp(prefix="pending-alerts-"))


def _probe(name: str, body) -> dict:
    root = _root()
    try:
        ok, detail = body(root)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _alerts(root, channel):
    return bb.pending_alerts(str(root), channel)


def _probes() -> list[dict]:
    def retired_by_id(root):
        ack = bb.post_alert(str(root), "stop", "info", "withdraw me")
        board = bb.read_board(str(root))
        aid = [a["id"] for a in board["alerts"] if a["text"] == "withdraw me"][0]
        bb.retire(str(root), aid, reason="withdrawn")
        return ack

    def retired_channel(root):
        bb.post_alert(str(root), "stop", "info", "channel note")
        bb.retire(str(root), "stop", reason="channel done")

    def retired_key(root):
        bb.post_handoff(str(root), "code-review", "E-900", "old note")
        bb.retire(str(root), "E-900", reason="superseded")

    def active(root):
        bb.post_alert(str(root), "stop", "info", "live note")

    def unrelated(root):
        bb.post_alert(str(root), "stop", "info", "live note")
        bb.write_key(str(root), "decision.old", "old", type_="decision")
        bb.retire(str(root), "decision.old", reason="superseded")

    def cli_retired(root):
        bb.post_alert(str(root), "stop", "info", "withdraw me")
        aid = [a["id"] for a in bb.read_board(str(root))["alerts"]
               if a["text"] == "withdraw me"][0]
        bb.retire(str(root), aid, reason="withdrawn")
        spec = importlib.util.spec_from_file_location(
            "bb_cli_pending_alerts_probe",
            ROOT / "hooks" / "scripts" / "blackboard.py")
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.cmd_alerts(SimpleNamespace(
                project_root=str(root), channel="stop"))
        return SimpleNamespace(stdout=buf.getvalue(), returncode=rc)

    def consumed(root):
        bb.post_alert(str(root), "stop", "info", "live note")

    def check_empty(root, channel):
        live = _alerts(root, channel)
        return live == [], f"alerts={live!r}"

    def check_active(root, _ack=None):
        live = _alerts(root, "stop")
        return len(live) == 1 and live[0]["text"] == "live note", \
            f"alerts={live!r}"

    def check_cli(root, proc):
        payload = json.loads(proc.stdout)
        return payload.get("alerts") == [] and proc.returncode == 0, \
            f"alerts={payload.get('alerts')!r} rc={proc.returncode}"

    def check_consume(root, _ack=None):
        taken = bb.consume_alerts(str(root), "stop")
        return len(taken) == 1 and _alerts(root, "stop") == [], \
            f"taken={len(taken)} alerts={_alerts(root, 'stop')!r}"

    return [
        _probe(PROBE_NAMES[0], lambda r: (retired_by_id(r),
                                          check_empty(r, "stop"))[1]),
        _probe(PROBE_NAMES[1], lambda r: (retired_channel(r),
                                          check_empty(r, "stop"))[1]),
        _probe(PROBE_NAMES[2], lambda r: (retired_key(r),
                                          check_empty(r, "handoff.code-review"))[1]),
        _probe(PROBE_NAMES[3], lambda r: (active(r), check_active(r))[1]),
        _probe(PROBE_NAMES[4], lambda r: (unrelated(r), check_active(r))[1]),
        _probe(PROBE_NAMES[5], lambda r: check_cli(r, cli_retired(r))),
        _probe(PROBE_NAMES[6], lambda r: (
            bb.pending_alerts(os.path.join(str(r), "never")) == [],
            "missing=empty")),
        _probe(PROBE_NAMES[7], lambda r: (consumed(r), check_consume(r))[1]),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: raw pending_alerts without retired filtering")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = bb.pending_alerts
    if _BROKEN:
        bb.pending_alerts = _raw_pending_alerts
    try:
        results = _probes()
    finally:
        bb.pending_alerts = original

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
    print(f"pending_alerts_retired_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
