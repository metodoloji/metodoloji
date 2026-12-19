#!/usr/bin/env python3
"""bench_retired_canvas_scope_closure — does the scope closure skip a retired canvas node?

    python3 scripts/bench/bench_retired_canvas_scope_closure.py --samples docs/experiments/E-370/raw/samples.jsonl
    python3 scripts/bench/bench_retired_canvas_scope_closure.py --broken   # rule-7 control

Probes:
  1. _memory_scope_nodes omits a retired canvas linked to the memory key
  2. the memory key linked through a retired canvas to a scoped record inherits no scope
  3. rebuild from the event log keeps the retired canvas out of the closure
  4. preserved invariant: an active canvas stays in the closure and passes the linked record scope
  5. preserved invariant: a direct link from the memory key to a scoped record yields its scope
  6. preserved invariant: a live memory-key chain to a scoped record yields the scope
  7. preserved invariant: a retired memory key returns no nodes or scope
  8. preserved invariant: a retired key in the closure still stops traversal

`--broken` disables canvas-node retirement normalization (the pre-fix closure),
so a retired canvas node is traversed and passes scope through.

The metric is `retired_canvas_scope_closure_accuracy`.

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

THRESHOLD = "retired_canvas_scope_closure_accuracy == 1.0"

PROBE_NAMES = (
    "_memory_scope_nodes omits a retired canvas linked to the memory key",
    "the memory key linked through a retired canvas to a scoped record inherits no scope",
    "rebuild from the event log keeps the retired canvas out of the closure",
    "preserved invariant: an active canvas stays in the closure and passes the linked record scope",
    "preserved invariant: a direct link from the memory key to a scoped record yields its scope",
    "preserved invariant: a live memory-key chain to a scoped record yields the scope",
    "preserved invariant: a retired memory key returns no nodes or scope",
    "preserved invariant: a retired key in the closure still stops traversal",
)

_BROKEN = False


def _record(root: pathlib.Path, rid: str, scope: str) -> None:
    path = root / "docs" / "experiments" / f"{rid}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"## Experiment: {rid} — Test\n\n"
        f"- **Date:** 2026-12-19\n"
        f"- **Code Scope:** {scope}\n",
        encoding="utf-8",
    )


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-canvas-scope-"))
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


def _retired_canvas_chain(root):
    _record(root, "E-900", "src/core.py")
    bb.write_key(str(root), "fix.x", "do it", type_="fix")
    bb.canvas_create(str(root), "m")
    bb.link(str(root), "fix.x", "canvas:m", "relates")
    bb.link(str(root), "canvas:m", "E-900", "relates")
    bb.retire(str(root), "m", reason="old")


def _active_canvas_chain(root):
    _record(root, "E-900", "src/core.py")
    bb.write_key(str(root), "fix.x", "do it", type_="fix")
    bb.canvas_create(str(root), "m")
    bb.link(str(root), "fix.x", "canvas:m", "relates")
    bb.link(str(root), "canvas:m", "E-900", "relates")


def _direct_record(root):
    _record(root, "E-900", "src/core.py")
    bb.write_key(str(root), "fix.x", "do it", type_="fix")
    bb.link(str(root), "fix.x", "E-900", "relates")


def _live_memory_chain(root):
    _record(root, "E-900", "src/core.py")
    bb.write_key(str(root), "fix.x", "do it", type_="fix")
    bb.write_key(str(root), "decision.y", "d", type_="decision")
    bb.link(str(root), "fix.x", "decision.y", "relates")
    bb.link(str(root), "decision.y", "E-900", "relates")


def _retired_memory_key(root):
    _direct_record(root)
    bb.retire(str(root), "fix.x", reason="old")


def _retired_key_in_chain(root):
    _record(root, "E-900", "src/core.py")
    bb.write_key(str(root), "fix.x", "do it", type_="fix")
    bb.write_key(str(root), "decision.y", "d", type_="decision")
    bb.link(str(root), "fix.x", "decision.y", "relates")
    bb.link(str(root), "decision.y", "E-900", "relates")
    bb.retire(str(root), "decision.y", reason="old")


def _nodes(root):
    return bb._memory_scope_nodes(bb.read_board(str(root)), "fix.x")


def _scope(root):
    return bb._memory_scope(str(root), "fix.x", bb.read_board(str(root)))


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _retired_canvas_chain, _nodes,
               lambda r, res: ("canvas:m" not in res,
                               f"nodes={res!r}")),
        _probe(PROBE_NAMES[1], _retired_canvas_chain, _scope,
               lambda r, res: (res == "", f"scope={res!r}")),
        _probe(PROBE_NAMES[2], _retired_canvas_chain,
               lambda r: (_nodes(r), bb.rebuild(str(r)), _nodes(r)),
               lambda r, res: ("canvas:m" not in res[2] and _scope(r) == "",
                               f"rebuilt nodes={res[2]!r} scope={_scope(r)!r}")),
        _probe(PROBE_NAMES[3], _active_canvas_chain,
               lambda r: (_nodes(r), _scope(r)),
               lambda r, res: ("canvas:m" in res[0]
                               and res[1] == "src/core.py",
                               f"nodes={res[0]!r} scope={res[1]!r}")),
        _probe(PROBE_NAMES[4], _direct_record, _scope,
               lambda r, res: (res == "src/core.py", f"scope={res!r}")),
        _probe(PROBE_NAMES[5], _live_memory_chain, _scope,
               lambda r, res: (res == "src/core.py", f"scope={res!r}")),
        _probe(PROBE_NAMES[6], _retired_memory_key,
               lambda r: (_nodes(r), _scope(r)),
               lambda r, res: (res[0] == [] and res[1] == "",
                               f"nodes={res[0]!r} scope={res[1]!r}")),
        _probe(PROBE_NAMES[7], _retired_key_in_chain,
               lambda r: (_nodes(r), _scope(r)),
               lambda r, res: ("decision.y" not in res[0]
                               and res[1] == "",
                               f"nodes={res[0]!r} scope={res[1]!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: retired canvas node is traversed")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original = bb._retired_node
    if _BROKEN:
        bb._retired_node = lambda board, node: (
            node if node in (board.get("retired") or {}) else None)
    try:
        results = _probes()
    finally:
        bb._retired_node = original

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
    print(f"retired_canvas_scope_closure_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
