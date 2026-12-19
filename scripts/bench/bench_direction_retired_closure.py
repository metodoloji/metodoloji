#!/usr/bin/env python3
"""bench_direction_retired_closure — does direction liveness walk through retired nodes?

    python3 scripts/bench/bench_direction_retired_closure.py --samples docs/experiments/E-373/raw/samples.jsonl
    python3 scripts/bench/bench_direction_retired_closure.py --broken   # rule-7 control

Probes:
  1. a hot run linked to direction only through a retired canvas reports linked_to_hot false
  2. a hot run linked to direction only through a retired key reports linked_to_hot false and emits the direction drift warning
  3. rebuild from the event log keeps the retired-intermediate drift finding
  4. preserved invariant: a direct link from the hot run to direction reports linked_to_hot true with no drift warning
  5. preserved invariant: a live key intermediate reports linked_to_hot true
  6. preserved invariant: a live canvas intermediate reports linked_to_hot true
  7. preserved invariant: a retired direction stays absent and unwarned
  8. preserved invariant: an unlinked hot run reports linked_to_hot false with the drift warning

`--broken` disables retired-node filtering in _linked_within (the pre-fix
walk), so a path through withdrawn state reads as a live direction link.

The metric is `direction_retired_closure_accuracy`.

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
from modules import blackboard_diagnostics as diag  # noqa: E402

THRESHOLD = "direction_retired_closure_accuracy == 1.0"

PROBE_NAMES = (
    "a hot run linked to direction only through a retired canvas reports linked_to_hot false",
    "a hot run linked to direction only through a retired key reports linked_to_hot false and emits the direction drift warning",
    "rebuild from the event log keeps the retired-intermediate drift finding",
    "preserved invariant: a direct link from the hot run to direction reports linked_to_hot true with no drift warning",
    "preserved invariant: a live key intermediate reports linked_to_hot true",
    "preserved invariant: a live canvas intermediate reports linked_to_hot true",
    "preserved invariant: a retired direction stays absent and unwarned",
    "preserved invariant: an unlinked hot run reports linked_to_hot false with the drift warning",
)

_BROKEN = False

_NOW = 1_800_000_000.0


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="direction-retired-closure-"))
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


def _base(root):
    bb.write_key(str(root), "direction", "north", type_="direction")
    bb.write_key(str(root), "story.1", "v", type_="state", hot=True)


def _retired_canvas_path(root):
    _base(root)
    bb.canvas_create(str(root), "m")
    bb.link(str(root), "story.1", "canvas:m", "relates")
    bb.link(str(root), "canvas:m", "direction", "informs")
    bb.retire(str(root), "m", reason="old")


def _retired_key_path(root):
    _base(root)
    bb.write_key(str(root), "mid", "v")
    bb.link(str(root), "story.1", "mid", "relates")
    bb.link(str(root), "mid", "direction", "informs")
    bb.retire(str(root), "mid", reason="old")


def _direct(root):
    _base(root)
    bb.link(str(root), "story.1", "direction", "informs")


def _live_key_path(root):
    _base(root)
    bb.write_key(str(root), "mid", "v")
    bb.link(str(root), "story.1", "mid", "relates")
    bb.link(str(root), "mid", "direction", "informs")


def _live_canvas_path(root):
    _base(root)
    bb.canvas_create(str(root), "m")
    bb.link(str(root), "story.1", "canvas:m", "relates")
    bb.link(str(root), "canvas:m", "direction", "informs")


def _retired_direction(root):
    _base(root)
    bb.link(str(root), "story.1", "direction", "informs")
    bb.retire(str(root), "direction", reason="paused")


def _unlinked(root):
    _base(root)


def _doctor(root):
    return bb.doctor(str(root))


def _linked(root, doc):
    return doc["checks"]["direction"]["linked_to_hot"]


def _drift_warned(doc):
    return any("direction drift" in w for w in doc.get("signal_warnings", []))


def _rebuild(root):
    bb.rebuild(str(root))
    return bb.doctor(str(root))


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_canvas_path, _doctor,
               lambda r, doc: (_linked(r, doc) is False,
                               f"linked_to_hot={_linked(r, doc)!r}")),
        _probe(PROBE_NAMES[1], _retired_key_path, _doctor,
               lambda r, doc: (_linked(r, doc) is False
                               and _drift_warned(doc),
                               f"linked_to_hot={_linked(r, doc)!r} drift={_drift_warned(doc)}")),
        _probe(PROBE_NAMES[2], lambda r: (_retired_canvas_path(r), bb.rebuild(str(r))),
               _doctor,
               lambda r, doc: (_linked(r, doc) is False and _drift_warned(doc),
                               f"rebuilt linked_to_hot={_linked(r, doc)!r} drift={_drift_warned(doc)}")),
        _probe(PROBE_NAMES[3], _direct, _doctor,
               lambda r, doc: (_linked(r, doc) is True and not _drift_warned(doc),
                               f"linked_to_hot={_linked(r, doc)!r} drift={_drift_warned(doc)}")),
        _probe(PROBE_NAMES[4], _live_key_path, _doctor,
               lambda r, doc: (_linked(r, doc) is True and not _drift_warned(doc),
                               f"linked_to_hot={_linked(r, doc)!r}")),
        _probe(PROBE_NAMES[5], _live_canvas_path, _doctor,
               lambda r, doc: (_linked(r, doc) is True and not _drift_warned(doc),
                               f"linked_to_hot={_linked(r, doc)!r}")),
        _probe(PROBE_NAMES[6], _retired_direction, _doctor,
               lambda r, doc: (doc["checks"]["direction"]["present"] is False
                               and not _drift_warned(doc),
                               f"present={doc['checks']['direction']['present']!r}")),
        _probe(PROBE_NAMES[7], _unlinked, _doctor,
               lambda r, doc: (_linked(r, doc) is False and _drift_warned(doc),
                               f"linked_to_hot={_linked(r, doc)!r} drift={_drift_warned(doc)}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: direction walk traverses retired nodes")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = diag._linked_within
    if _BROKEN:
        diag._linked_within = lambda links, node, target, max_hops=2, retired=None: (
            original(links, node, target, max_hops=max_hops, retired=None))
    original_time = bb.time.time
    bb.time.time = lambda: _NOW
    try:
        results = _probes()
    finally:
        diag._linked_within = original
        bb.time.time = original_time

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
    print(f"direction_retired_closure_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
