#!/usr/bin/env python3
"""bench_link_retired_endpoint — does link refuse a retired endpoint?

    python3 scripts/bench/bench_link_retired_endpoint.py --samples docs/experiments/E-345/raw/samples.jsonl
    python3 scripts/bench/bench_link_retired_endpoint.py --broken   # rule-7 control

Probes:
  1. a link to a retired target is refused
  2. a link from a retired source is refused
  3. preserved invariant: a refusal adds no link
  4. preserved invariant: a link between active nodes still works
  5. preserved invariant: a forward link to a not-yet-written node still works

`--broken` disables the retired endpoint check, reproducing the pre-fix link.

The metric is `link_retired_endpoint_accuracy`.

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

THRESHOLD = "link_retired_endpoint_accuracy == 1.0"

PROBE_NAMES = (
    "a link to a retired target is refused",
    "a link from a retired source is refused",
    "preserved invariant: a refusal adds no link",
    "preserved invariant: a link between active nodes still works",
    "preserved invariant: a forward link to a not-yet-written node still works",
)

_BROKEN = False


def _write(root: pathlib.Path, key: str) -> None:
    bb.write_key(str(root), key, "value", type_="decision")


def _setup_retired(root: pathlib.Path) -> None:
    _write(root, "decision.live")
    _write(root, "decision.old")
    bb.retire(str(root), "decision.old", reason="superseded")


def _setup_active(root: pathlib.Path) -> None:
    _write(root, "decision.live")


def _probe(name: str, setup, endpoint_check, expect_ok: bool) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="link-retired-"))
    original = bb._link_retired_endpoint
    try:
        setup(root)
        before = len(bb.read_board(str(root))["links"])
        if _BROKEN:
            bb._link_retired_endpoint = lambda board, a, b: None
        ack = endpoint_check(root)
        board = bb.read_board(str(root))
        links = board["links"]
        ok = ack.get("ok") is expect_ok
        detail = f"ok={ack.get('ok')!r} links={links!r} error={ack.get('error')!r}"
        if expect_ok:
            ok = ok and len(links) == before + 1
        else:
            ok = ok and len(links) == before
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        bb._link_retired_endpoint = original
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    probe = lambda n, setup, fn, expect: _probe(PROBE_NAMES[n], setup, fn, expect)
    return [
        probe(0, _setup_retired,
              lambda r: bb.link(str(r), "decision.live", "decision.old"), False),
        probe(1, _setup_retired,
              lambda r: bb.link(str(r), "decision.old", "decision.live"), False),
        probe(2, _setup_retired,
              lambda r: bb.link(str(r), "decision.live", "decision.old"), False),
        probe(3, _setup_active,
              lambda r: bb.link(str(r), "decision.live", "decision.other"), True),
        probe(4, _setup_active,
              lambda r: bb.link(str(r), "decision.live", "story.forward"), True),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: let link accept retired endpoints")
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
    print(f"link_retired_endpoint_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
