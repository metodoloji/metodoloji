#!/usr/bin/env python3
"""bench_retired_hot_set — can set_hot resurrect a retired key as stored focus?

    python3 scripts/bench/bench_retired_hot_set.py --samples docs/experiments/E-352/raw/samples.jsonl
    python3 scripts/bench/bench_retired_hot_set.py --broken   # rule-7 control

Probes:
  1. set_hot on a retired key leaves the stored snapshot hot empty
  2. set_hot on a retired key acknowledges no hot focus
  3. a rebuild from the event log after retiring then setting hot keeps hot empty
  4. set_hot on a retired key clears a previously hot active key
  5. preserved invariant: set_hot on an active key sets stored hot
  6. preserved invariant: retiring the hot key still clears focus
  7. preserved invariant: set_hot with no key clears focus
  8. preserved invariant: rewriting a retired key with hot sets focus

`--broken` disables the retired-target guard (the pre-fix fold), so a hot
event on a retired key lands in the stored snapshot and survives replay.

The metric is `retired_hot_set_accuracy`.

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
from modules import blackboard_fold as fold  # noqa: E402

THRESHOLD = "retired_hot_set_accuracy == 1.0"

PROBE_NAMES = (
    "set_hot on a retired key leaves the stored snapshot hot empty",
    "set_hot on a retired key acknowledges no hot focus",
    "a rebuild from the event log after retiring then setting hot keeps hot empty",
    "set_hot on a retired key clears a previously hot active key",
    "preserved invariant: set_hot on an active key sets stored hot",
    "preserved invariant: retiring the hot key still clears focus",
    "preserved invariant: set_hot with no key clears focus",
    "preserved invariant: rewriting a retired key with hot sets focus",
)

_BROKEN = False


def _stored_hot(root: pathlib.Path):
    path = root / ".metodoloji" / "blackboard.json"
    return json.loads(path.read_text(encoding="utf-8")).get("hot")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-hot-set-"))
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
    bb.write_key(str(root), "story.1-1", "done", type_="state")
    bb.retire(str(root), "story.1-1", reason="finished")


def _active_key(root):
    bb.write_key(str(root), "story.1-2", "queued", type_="state")


def _hot_active(root):
    _active_key(root)
    bb.set_hot(str(root), "story.1-2")


def _hot_then_retired(root):
    _active_key(root)
    bb.set_hot(str(root), "story.1-2")
    bb.retire(str(root), "story.1-2", reason="finished")


def _set_hot(root, key):
    return bb.set_hot(str(root), key)


def _rewrite_hot(root):
    return bb.write_key(str(root), "story.1-1", "restarted", type_="state",
                        hot=True)


def _check(root, result):
    return _stored_hot(root) is None, f"stored_hot={_stored_hot(root)!r}"


def _check_none(root, result):
    return result == {"ok": True, "hot": None}, f"ack={result!r}"


def _check_rebuild(root, result=None):
    bb.rebuild(str(root))
    return _stored_hot(root) is None, f"stored_hot={_stored_hot(root)!r}"


def _check_hot(root, want):
    got = _stored_hot(root)
    return got == want and bb.read_board(str(root)).get("hot") == want, \
        f"stored_hot={got!r}"


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_key,
               lambda r: _set_hot(r, "story.1-1"), _check),
        _probe(PROBE_NAMES[1], _retired_key,
               lambda r: _set_hot(r, "story.1-1"), _check_none),
        _probe(PROBE_NAMES[2], _retired_key,
               lambda r: _set_hot(r, "story.1-1"), _check_rebuild),
        _probe(PROBE_NAMES[3], lambda r: (_active_key(r), _retired_key(r),
                                          bb.set_hot(str(r), "story.1-2")),
               lambda r: _set_hot(r, "story.1-1"), _check),
        _probe(PROBE_NAMES[4], _active_key,
               lambda r: _set_hot(r, "story.1-2"),
               lambda r, res: _check_hot(r, "story.1-2")),
        _probe(PROBE_NAMES[5], _hot_then_retired, lambda r: None, _check),
        _probe(PROBE_NAMES[6], _hot_active,
               lambda r: _set_hot(r, None), _check),
        _probe(PROBE_NAMES[7], _retired_key, _rewrite_hot,
               lambda r, res: _check_hot(r, "story.1-1")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: disable the retired hot-target guard")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = fold._hot_target_allowed
    if _BROKEN:
        fold._hot_target_allowed = lambda board, key: True
    try:
        results = _probes()
    finally:
        fold._hot_target_allowed = original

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
    print(f"retired_hot_set_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
