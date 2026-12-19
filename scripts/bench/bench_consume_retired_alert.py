#!/usr/bin/env python3
"""bench_consume_retired_alert — does consume deliver a retired alert?

    python3 scripts/bench/bench_consume_retired_alert.py --samples docs/experiments/E-357/raw/samples.jsonl
    python3 scripts/bench/bench_consume_retired_alert.py --broken   # rule-7 control

Probes:
  1. consume returns no alert retired by id
  2. consume returns no alert on a retired channel
  3. consume returns no handoff alert citing a retired key
  4. preserved invariant: consume returns an active alert
  5. preserved invariant: on a mixed channel consume returns the live alert only
  6. preserved invariant: consume clears the live alerts it delivered
  7. the CLI consume command omits a retired alert
  8. preserved invariant: consuming a channel with only a retired alert still clears it from the board
  9. preserved invariant: consume on a missing project stays empty

`--broken` restores the raw delivery (the pre-fix consume_alerts), so a
retired alert is returned to its consumer.

The metric is `consume_retired_alert_accuracy`.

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

THRESHOLD = "consume_retired_alert_accuracy == 1.0"

PROBE_NAMES = (
    "consume returns no alert retired by id",
    "consume returns no alert on a retired channel",
    "consume returns no handoff alert citing a retired key",
    "preserved invariant: consume returns an active alert",
    "preserved invariant: on a mixed channel consume returns the live alert only",
    "preserved invariant: consume clears the live alerts it delivered",
    "the CLI consume command omits a retired alert",
    "preserved invariant: consuming a channel with only a retired alert still clears it from the board",
    "preserved invariant: consume on a missing project stays empty",
)

_BROKEN = False


def _raw_consume_alerts(project_root: str, channel: str) -> list:
    def mut(board):
        take = [a for a in board["alerts"] if a["channel"] == channel]
        if take:
            ev = {"event": "consume", "channel": channel, "ts": bb.time.time()}
            bb._append_event(bb.board_paths(project_root), ev)
            bb._apply_event(board, ev)
        return board, take

    try:
        return bb._mutate(project_root, mut)
    except Exception:
        return []


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="consume-retired-alert-"))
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


def _retired_by_id(root):
    ack = bb.post_alert(str(root), "stop", "info", "withdraw me")
    id_by_text = {}
    id_by_text[ack["id"]] = "withdraw me"
    aid = [a["id"] for a in bb.read_board(str(root))["alerts"]
           if a["text"] == "withdraw me"][0]
    bb.retire(str(root), aid, reason="withdrawn")


def _retired_channel(root):
    bb.post_alert(str(root), "stop", "info", "channel note")
    bb.retire(str(root), "stop", reason="done")


def _retired_key(root):
    bb.write_key(str(root), "E-900", "old", type_="state")
    bb.post_handoff(str(root), "code-review", "E-900", "old note")
    bb.retire(str(root), "E-900", reason="superseded")


def _active(root):
    bb.post_alert(str(root), "stop", "info", "live note")


def _mixed(root):
    bb.post_alert(str(root), "stop", "info", "old note")
    old_id = [a["id"] for a in bb.read_board(str(root))["alerts"]
              if a["text"] == "old note"][0]
    bb.retire(str(root), old_id, reason="withdrawn")
    bb.post_alert(str(root), "stop", "info", "live note")


def _cli_retired(root):
    bb.post_alert(str(root), "stop", "info", "withdraw me")
    aid = [a["id"] for a in bb.read_board(str(root))["alerts"]
           if a["text"] == "withdraw me"][0]
    bb.retire(str(root), aid, reason="withdrawn")
    spec = importlib.util.spec_from_file_location(
        "bb_cli_consume_probe", ROOT / "hooks" / "scripts" / "blackboard.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.cmd_consume(SimpleNamespace(
            project_root=str(root), channel="stop"))
    return SimpleNamespace(stdout=buf.getvalue(), returncode=rc)


def _consume_stop(root):
    return bb.consume_alerts(str(root), "stop")


def _consume_handoff(root):
    return bb.consume_alerts(str(root), "handoff.code-review")


def _check_empty(root, taken):
    return taken == [], f"taken={len(taken)}"


def _check_one_live(root, taken, text="live note"):
    texts = [a["text"] for a in taken]
    ok = len(taken) == 1 and texts == [text]
    return ok, f"taken={texts!r}"


def _check_cleared(root, taken):
    pending = bb.pending_alerts(str(root), "stop")
    return len(taken) == 1 and pending == [], \
        f"taken={len(taken)} pending={len(pending)}"


def _check_cli(root, proc):
    payload = json.loads(proc.stdout)
    ok = proc.returncode == 0 and payload.get("alerts") == []
    return ok, f"alerts={payload.get('alerts')!r} rc={proc.returncode}"


def _check_retired_cleared(root, taken):
    alerts = bb.read_board(str(root))["alerts"]
    texts = [a["text"] for a in alerts]
    ok = taken == [] and "withdraw me" not in texts
    return ok, f"taken={len(taken)} alerts={texts!r}"


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_by_id, _consume_stop, _check_empty),
        _probe(PROBE_NAMES[1], _retired_channel, _consume_stop, _check_empty),
        _probe(PROBE_NAMES[2], _retired_key, _consume_handoff, _check_empty),
        _probe(PROBE_NAMES[3], _active, _consume_stop, _check_one_live),
        _probe(PROBE_NAMES[4], _mixed, _consume_stop, _check_one_live),
        _probe(PROBE_NAMES[5], _active, _consume_stop, _check_cleared),
        _probe(PROBE_NAMES[7], _retired_by_id, _consume_stop,
               _check_retired_cleared),
        _probe(PROBE_NAMES[8],
               lambda r: None,
               lambda r: bb.consume_alerts(os.path.join(str(r), "never"), "stop"),
               lambda r, taken: (taken == [], f"taken={len(taken)}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: raw consume_alerts without retired filtering")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = bb.consume_alerts
    if _BROKEN:
        bb.consume_alerts = _raw_consume_alerts

    # Probe 7 calls the CLI in a fresh board without consuming first; handle it
    # separately so the setup stays deterministic.
    def cli_probe():
        root = pathlib.Path(tempfile.mkdtemp(prefix="consume-retired-cli-"))
        try:
            proc = _cli_retired(root)
            ok, detail = _check_cli(root, proc)
            return {"check": PROBE_NAMES[6], "ok": bool(ok), "detail": detail,
                    "impl": "broken" if _BROKEN else "product"}
        except Exception as exc:
            return {"check": PROBE_NAMES[6], "ok": False,
                    "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                    "impl": "broken" if _BROKEN else "product"}
        finally:
            shutil.rmtree(root, ignore_errors=True)

    try:
        results = _probes()
        results.insert(6, cli_probe())
    finally:
        bb.consume_alerts = original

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
    print(f"consume_retired_alert_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
