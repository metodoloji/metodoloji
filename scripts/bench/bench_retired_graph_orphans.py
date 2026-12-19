#!/usr/bin/env python3
"""bench_retired_graph_orphans — does the graph treat retired keys as nodes?

    python3 scripts/bench/bench_retired_graph_orphans.py --samples docs/experiments/E-336/raw/samples.jsonl
    python3 scripts/bench/bench_retired_graph_orphans.py --broken   # rule-7 control

Probes:
  1. an edge to a retired key reports that endpoint as an orphan
  2. an edge between two retired keys reports both endpoints as orphans
  3. preserved invariant: an edge between active keys has no orphan
  4. preserved invariant: a mixed edge reports only the retired endpoint
  5. preserved invariant: a board with no links has no orphans

`--broken` hides the retired plane from the doctor read, reproducing the pre-fix
behaviour where every key still counted as a graph node.

The metric is `retired_graph_orphan_accuracy`.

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

THRESHOLD = "retired_graph_orphan_accuracy == 1.0"

PROBE_NAMES = (
    "an edge to a retired key reports that endpoint as an orphan",
    "an edge between two retired keys reports both endpoints as orphans",
    "preserved invariant: an edge between active keys has no orphan",
    "preserved invariant: a mixed edge reports only the retired endpoint",
    "preserved invariant: a board with no links has no orphans",
)

_BROKEN = False


def _write(root: pathlib.Path, key: str) -> None:
    bb.write_key(str(root), key, "value", type_="state")


def _link(root: pathlib.Path, a: str, b: str) -> None:
    bb.link(str(root), a, b, relation="related")


def _setup_retired_endpoint(root: pathlib.Path) -> None:
    _write(root, "story.1-1")
    _write(root, "decision.old")
    _link(root, "story.1-1", "decision.old")
    bb.retire(str(root), "decision.old", reason="superseded")


def _setup_two_retired(root: pathlib.Path) -> None:
    _write(root, "decision.old1")
    _write(root, "decision.old2")
    _link(root, "decision.old1", "decision.old2")
    bb.retire(str(root), "decision.old1", reason="superseded")
    bb.retire(str(root), "decision.old2", reason="superseded")


def _setup_active(root: pathlib.Path) -> None:
    _write(root, "story.1-1")
    _write(root, "decision.live")
    _link(root, "story.1-1", "decision.live")


def _setup_mixed(root: pathlib.Path) -> None:
    _write(root, "decision.live")
    _write(root, "decision.old")
    _link(root, "decision.live", "decision.old")
    bb.retire(str(root), "decision.old", reason="superseded")


def _setup_empty(root: pathlib.Path) -> None:
    _write(root, "story.1-1")


def _probe(name: str, setup, expected) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-graph-"))
    original = bb.read_board

    def _pre_fix_read(project_root: str) -> dict:
        board = original(project_root)
        board["retired"] = {}
        return board

    try:
        setup(root)
        if _BROKEN:
            bb.read_board = _pre_fix_read
        graph = diag.doctor(str(root))["checks"]["graph"]
        orphans = graph.get("orphans") or []
        ok = sorted(orphans) == sorted(expected)
        return {"check": name, "ok": ok,
                "detail": f"orphans={orphans!r} expected={sorted(expected)!r}",
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        bb.read_board = original
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _setup_retired_endpoint, ["decision.old"]),
        _probe(PROBE_NAMES[1], _setup_two_retired,
               ["decision.old1", "decision.old2"]),
        _probe(PROBE_NAMES[2], _setup_active, []),
        _probe(PROBE_NAMES[3], _setup_mixed, ["decision.old"]),
        _probe(PROBE_NAMES[4], _setup_empty, []),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: let retired keys remain graph nodes")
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
    print(f"retired_graph_orphan_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
