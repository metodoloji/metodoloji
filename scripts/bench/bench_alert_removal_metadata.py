#!/usr/bin/env python3
"""bench_alert_removal_metadata — do removed alerts drop freshness metadata?

    python3 scripts/bench/bench_alert_removal_metadata.py --samples docs/experiments/E-342/raw/samples.jsonl
    python3 scripts/bench/bench_alert_removal_metadata.py --broken   # rule-7 control

Probes:
  1. consuming a channel removes its alert's witness anchor
  2. consuming a channel removes its alert's retired marker
  3. preserved invariant: an unrelated key's witness and marker remain
  4. TTL cleanup removes an expired handoff alert's witness and marker
  5. alert cap eviction removes the evicted witness and keeps the newest

`--broken` disables the alert-metadata cleanup, reproducing the pre-fix fold.

The metric is `alert_removal_metadata_accuracy`.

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
from modules import blackboard_fold as fold  # noqa: E402

THRESHOLD = "alert_removal_metadata_accuracy == 1.0"

PROBE_NAMES = (
    "consuming a channel removes its alert's witness anchor",
    "consuming a channel removes its alert's retired marker",
    "preserved invariant: an unrelated key's witness and marker remain",
    "TTL cleanup removes an expired handoff alert's witness and marker",
    "alert cap eviction removes the evicted witness and keeps the newest",
)

_BROKEN = False


def _git(root: pathlib.Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        stdin=subprocess.DEVNULL, check=False)


def _base_repo() -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="alert-meta-"))
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", "baseline")
    return root


def _post(root: pathlib.Path, channel: str, text: str) -> str:
    ack = bb.post_alert(str(root), channel, "handoff", text)
    return str(ack.get("id") or "")


def _probe(name: str, setup, check) -> dict:
    root = _base_repo()
    original = fold._drop_alert_metadata
    try:
        if _BROKEN:
            fold._drop_alert_metadata = lambda board, ids: None
        ctx = setup(root)
        board = bb.read_board(str(root))
        ok, detail = check(root, board, ctx)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        fold._drop_alert_metadata = original
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    def check_witness(root, board, ctx):
        aid = ctx
        return aid not in (board.get("witness") or {}), (
            f"alert={aid!r} witness={sorted((board.get('witness') or {}))}")

    def check_retired(root, board, ctx):
        aid = ctx
        return aid not in (board.get("retired") or {}), (
            f"alert={aid!r} retired={sorted((board.get('retired') or {}))}")

    def check_unrelated(root, board, ctx):
        ok = ("decision.keep" in (board.get("witness") or {})
              and "decision.keep" in (board.get("retired") or {}))
        return ok, (f"witness={sorted((board.get('witness') or {}))} "
                    f"retired={sorted((board.get('retired') or {}))}")

    def check_ttl(root, board, ctx):
        aid = "aexpired"
        ok = ("aexpired" not in (board.get("witness") or {})
              and "aexpired" not in (board.get("retired") or {})
              and "aalive" in (board.get("witness") or {}))
        return ok, (f"witness={sorted((board.get('witness') or {}))} "
                    f"retired={sorted((board.get('retired') or {}))}")

    def check_cap(root, board, ctx):
        first, second = ctx
        ok = (first not in (board.get("witness") or {})
              and second in (board.get("witness") or {}))
        return ok, (f"first={first!r} second={second!r} "
                    f"witness={sorted((board.get('witness') or {}))}")

    def setup_ttl(root):
        board = bb._empty_board()
        old = 1.0
        now = __import__("time").time()
        board["alerts"] = [
            {"id": "aexpired", "channel": "handoff.test", "kind": "handoff",
             "text": "E-1: old", "ts": old},
            {"id": "aalive", "channel": "session", "kind": "info",
             "text": "alive", "ts": now},
        ]
        board["witness"] = {
            "aexpired": {"commit": "abc", "tree": "t", "scope": "s", "ts": old},
            "aalive": {"commit": "abc", "tree": "t", "scope": "s", "ts": now},
        }
        board["retired"] = {
            "aexpired": {"reason": "withdrawn", "ts": old},
            "aalive": {"reason": "kept", "ts": now},
        }
        bb._cleanup_stale_handoffs(board)
        bb._write_snapshot_atomic(bb.board_paths(str(root)), board)

    def setup_cap(root):
        old_cap = bb.MAX_ALERTS
        try:
            bb.MAX_ALERTS = 1
            first = _post(root, "handoff.one", "E-998: first")
            second = _post(root, "handoff.two", "E-997: second")
            return (first, second)
        finally:
            bb.MAX_ALERTS = old_cap

    return [
        _probe(PROBE_NAMES[0], lambda r: _setup_consumed_ack(r), check_witness),
        _probe(PROBE_NAMES[1], lambda r: _setup_consumed_ack(r), check_retired),
        _probe(PROBE_NAMES[2], _setup_consumed_unrelated, check_unrelated),
        _probe(PROBE_NAMES[3], setup_ttl, check_ttl),
        _probe(PROBE_NAMES[4], setup_cap, check_cap),
    ]


def _setup_consumed_ack(root: pathlib.Path) -> str:
    aid = _post(root, "handoff.test", "E-999: fixture")
    bb.retire(str(root), aid, reason="withdrawn")
    bb.consume_alerts(str(root), "handoff.test")
    return aid


def _setup_consumed_unrelated(root: pathlib.Path) -> str:
    bb.write_key(str(root), "decision.keep", "keep", type_="decision")
    bb.retire(str(root), "decision.keep", reason="kept")
    aid = _post(root, "handoff.test", "E-999: fixture")
    bb.consume_alerts(str(root), "handoff.test")
    return aid


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: let removed alerts keep freshness metadata")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    results = _probes()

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
    print(f"alert_removal_metadata_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
