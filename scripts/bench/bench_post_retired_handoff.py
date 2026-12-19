#!/usr/bin/env python3
"""bench_post_retired_handoff — can a hand-off be posted from a retired key?

    python3 scripts/bench/bench_post_retired_handoff.py --samples docs/experiments/E-354/raw/samples.jsonl
    python3 scripts/bench/bench_post_retired_handoff.py --broken   # rule-7 control

Probes:
  1. post_handoff from a retired key is refused
  2. a refused post adds no alert to the board
  3. a refused post yields no waiting handoff
  4. replace_handoff with a retired source and no waiting signal is refused
  5. preserved invariant: post_handoff from an active key posts a waiting signal
  6. preserved invariant: post_handoff from a not-yet-written key still posts
  7. preserved invariant: replace_handoff on a live signal from an active key still replaces it in place

`--broken` disables the retired-source guard (the pre-fix path), so a retired
source posts an alert that every reader hides.

The metric is `post_retired_handoff_accuracy`.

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
from modules import blackboard_handoff as handoff  # noqa: E402

THRESHOLD = "post_retired_handoff_accuracy == 1.0"

PROBE_NAMES = (
    "post_handoff from a retired key is refused",
    "a refused post adds no alert to the board",
    "a refused post yields no waiting handoff",
    "replace_handoff with a retired source and no waiting signal is refused",
    "preserved invariant: post_handoff from an active key posts a waiting signal",
    "preserved invariant: post_handoff from a not-yet-written key still posts",
    "preserved invariant: replace_handoff on a live signal from an active key still replaces it in place",
)

_BROKEN = False


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="post-retired-handoff-"))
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


def _retired_key(root):
    bb.write_key(str(root), "E-900", "old", type_="state")
    bb.retire(str(root), "E-900", reason="superseded")


def _active_key(root):
    bb.write_key(str(root), "E-901", "live", type_="state")


def _noop(root):
    return None


def _post_retired(root):
    return bb.post_handoff(str(root), "code-review", "E-900", "do it")


def _post_active(root):
    return bb.post_handoff(str(root), "code-review", "E-901", "do it")


def _post_forward(root):
    return bb.post_handoff(str(root), "code-review", "E-999", "do it")


def _replace_retired(root):
    return bb.replace_handoff(str(root), "code-review", "E-900", "fixed")


def _replace_active(root):
    bb.post_handoff(str(root), "code-review", "E-901", "draft")
    return bb.replace_handoff(str(root), "code-review", "E-901", "fixed")


def _signals(root):
    return bb.pending_handoffs(str(root), "code-review")


def _check_refused(root, result):
    ok = (result.get("ok") is False and result.get("retired") is True
          and "retired" in str(result.get("error", "")).lower())
    return ok, f"ack={result!r}"


def _check_no_alert(root, result):
    board = bb.read_board(str(root))
    handoffs = [a for a in board["alerts"]
                if a.get("channel") == "handoff.code-review"]
    return handoffs == [], f"alerts={len(handoffs)}"


def _check_no_waiting(root, result):
    return _signals(root) == [], f"waiting={len(_signals(root))}"


def _check_waiting(root, result):
    sigs = _signals(root)
    ok = (result.get("ok") is True and len(sigs) == 1
          and "do it" in sigs[0]["text"])
    return ok, f"ack={result.get('ok')} waiting={len(sigs)}"


def _check_replaced(root, result):
    sigs = _signals(root)
    ok = (result.get("ok") is True and result.get("replaced") is True
          and len(sigs) == 1 and "fixed" in sigs[0]["text"]
          and "draft" not in sigs[0]["text"])
    return ok, f"ack={result!r} text={sigs[0]['text'] if sigs else None!r}"


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_key, _post_retired, _check_refused),
        _probe(PROBE_NAMES[1], _retired_key, _post_retired, _check_no_alert),
        _probe(PROBE_NAMES[2], _retired_key, _post_retired, _check_no_waiting),
        _probe(PROBE_NAMES[3], _retired_key, _replace_retired, _check_refused),
        _probe(PROBE_NAMES[4], _active_key, _post_active, _check_waiting),
        _probe(PROBE_NAMES[5], _noop, _post_forward, _check_waiting),
        _probe(PROBE_NAMES[6], _active_key, _replace_active, _check_replaced),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: disable the retired-source guard")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = handoff._retired_source_blocked
    if _BROKEN:
        handoff._retired_source_blocked = lambda board, key: False
    try:
        results = _probes()
    finally:
        handoff._retired_source_blocked = original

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
    print(f"post_retired_handoff_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
