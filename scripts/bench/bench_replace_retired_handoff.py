#!/usr/bin/env python3
"""bench_replace_retired_handoff — can replace_handoff edit a retired signal?

    python3 scripts/bench/bench_replace_retired_handoff.py --samples docs/experiments/E-344/raw/samples.jsonl
    python3 scripts/bench/bench_replace_retired_handoff.py --broken   # rule-7 control

Probes:
  1. replacing a retired alert id is refused
  2. replacing a retired alert leaves its text unchanged
  3. replacing a retired alert reports the retired state
  4. preserved invariant: a live waiting signal is still replaced in place
  5. preserved invariant: no waiting signal still posts a fresh one
  6. replacing a channel-retired signal is refused

`--broken` makes the retirement predicate always false, reproducing the pre-fix
behaviour where a retired signal was edited and reported as replaced.

The metric is `replace_retired_handoff_accuracy`.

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

THRESHOLD = "replace_retired_handoff_accuracy == 1.0"

PROBE_NAMES = (
    "replacing a retired alert id is refused",
    "replacing a retired alert leaves its text unchanged",
    "replacing a retired alert reports the retired state",
    "preserved invariant: a live waiting signal is still replaced in place",
    "preserved invariant: no waiting signal still posts a fresh one",
    "replacing a channel-retired signal is refused",
)

_BROKEN = False


def _post(root: pathlib.Path, note: str = "draft") -> str:
    bb.post_handoff(str(root), "ux", "prd.acme", note)
    board = bb.read_board(str(root))
    return str(board["alerts"][0]["id"])


def _setup_retired_id(root: pathlib.Path) -> str:
    aid = _post(root)
    bb.retire(str(root), aid, reason="withdrawn")
    return aid


def _setup_retired_channel(root: pathlib.Path) -> str:
    aid = _post(root)
    bb.retire(str(root), "handoff.ux", reason="withdrawn")
    return aid


def _setup_live(root: pathlib.Path) -> str:
    return _post(root)


def _setup_empty(root: pathlib.Path) -> None:
    return None


def _probe(name: str, setup, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="replace-retired-"))
    original = handoff._alert_retired
    try:
        ctx = setup(root)
        if _BROKEN:
            handoff._alert_retired = lambda alert, channel, markers: False
        ack = bb.replace_handoff(str(root), "ux", "prd.acme", "corrected")
        board = bb.read_board(str(root))
        ok, detail = check(root, board, ack, ctx)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        handoff._alert_retired = original
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    probe = lambda n, setup, check: _probe(PROBE_NAMES[n], setup, check)
    return [
        probe(0, _setup_retired_id,
              lambda r, b, a, c: (a.get("ok") is False,
                                  f"ok={a.get('ok')!r} ack={a!r}")),
        probe(1, _setup_retired_id,
              lambda r, b, a, c: (
                  any(x.get("id") == c and x.get("text") == "prd.acme: draft"
                      for x in b.get("alerts") or []),
                  f"alerts={b.get('alerts')!r}")),
        probe(2, _setup_retired_id,
              lambda r, b, a, c: (a.get("retired") is True
                                  and a.get("replaced") is False,
                                  f"retired={a.get('retired')!r} "
                                  f"replaced={a.get('replaced')!r}")),
        probe(3, _setup_live,
              lambda r, b, a, c: (
                  a.get("ok") is True and a.get("replaced") is True
                  and any(x.get("id") == c
                          and x.get("text") == "prd.acme: corrected"
                          for x in b.get("alerts") or []),
                  f"ack={a!r} alerts={b.get('alerts')!r}")),
        probe(4, _setup_empty,
              lambda r, b, a, c: (
                  a.get("ok") is True and a.get("replaced") is False
                  and len(b.get("alerts") or []) == 1,
                  f"ack={a!r} alerts={b.get('alerts')!r}")),
        probe(5, _setup_retired_channel,
              lambda r, b, a, c: (a.get("ok") is False
                                  and a.get("retired") is True,
                                  f"ok={a.get('ok')!r} ack={a!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: let replace_handoff edit retired signals")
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
    print(f"replace_retired_handoff_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
