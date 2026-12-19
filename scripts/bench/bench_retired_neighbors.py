#!/usr/bin/env python3
"""bench_retired_neighbors — do neighbors hide retired keys?

    python3 scripts/bench/bench_retired_neighbors.py --samples docs/experiments/E-337/raw/samples.jsonl
    python3 scripts/bench/bench_retired_neighbors.py --broken   # rule-7 control

Probes:
  1. an edge from an active key to a retired neighbor is excluded
  2. neighbors of a retired node are empty
  3. preserved invariant: an active neighbor is returned
  4. preserved invariant: the relation filter still applies
  5. preserved invariant: both edge directions are still returned

`--broken` hides the retired plane from the neighbor read, reproducing the
pre-fix behaviour where every key endpoint stayed live.

The metric is `retired_neighbor_visibility_accuracy`.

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

THRESHOLD = "retired_neighbor_visibility_accuracy == 1.0"

PROBE_NAMES = (
    "an edge from an active key to a retired neighbor is excluded",
    "neighbors of a retired node are empty",
    "preserved invariant: an active neighbor is returned",
    "preserved invariant: the relation filter still applies",
    "preserved invariant: both edge directions are still returned",
)

_BROKEN = False


def _write(root: pathlib.Path, key: str) -> None:
    bb.write_key(str(root), key, "value", type_="decision")


def _link(root: pathlib.Path, a: str, b: str, relation: str = "related") -> None:
    bb.link(str(root), a, b, relation=relation)


def _probe(name: str, setup, node: str, check, relation=None) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="retired-neighbors-"))
    original = bb.read_board

    def _pre_fix_read(project_root: str) -> dict:
        board = original(project_root)
        board["retired"] = {}
        return board

    try:
        setup(root)
        if _BROKEN:
            bb.read_board = _pre_fix_read
        nodes = [n["node"] for n in bb.neighbors(str(root), node, relation)]
        ok, detail = check(nodes)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        bb.read_board = original
        shutil.rmtree(root, ignore_errors=True)


def _setup_retired_neighbor(root: pathlib.Path) -> None:
    _write(root, "decision.live")
    _write(root, "decision.old")
    _link(root, "decision.live", "decision.old")
    bb.retire(str(root), "decision.old", reason="superseded")


def _setup_retired_node(root: pathlib.Path) -> None:
    _write(root, "decision.live")
    _write(root, "decision.old")
    _link(root, "decision.old", "decision.live")
    bb.retire(str(root), "decision.old", reason="superseded")


def _setup_active(root: pathlib.Path) -> None:
    _write(root, "decision.a")
    _write(root, "decision.b")
    _link(root, "decision.a", "decision.b")


def _setup_relation(root: pathlib.Path) -> None:
    _write(root, "decision.a")
    _write(root, "decision.b")
    _write(root, "decision.c")
    _link(root, "decision.a", "decision.b", relation="informs")
    _link(root, "decision.a", "decision.c", relation="related")


def _setup_directions(root: pathlib.Path) -> None:
    _write(root, "decision.a")
    _write(root, "decision.b")
    _write(root, "decision.c")
    _link(root, "decision.a", "decision.b", relation="informs")
    _link(root, "decision.c", "decision.a", relation="informs")


def _probes() -> list[dict]:
    def probe(n, setup, node, check, relation=None):
        return _probe(PROBE_NAMES[n], setup, node, check, relation)
    return [
        probe(0, _setup_retired_neighbor, "decision.live",
              lambda ns: (ns == [], f"neighbors={ns!r}")),
        probe(1, _setup_retired_node, "decision.old",
              lambda ns: (ns == [], f"neighbors={ns!r}")),
        probe(2, _setup_active, "decision.a",
              lambda ns: (ns == ["decision.b"], f"neighbors={ns!r}")),
        probe(3, _setup_relation, "decision.a",
              lambda ns: (ns == ["decision.b"], f"neighbors={ns!r}"),
              relation="informs"),
        probe(4, _setup_directions, "decision.a",
              lambda ns: (sorted(ns) == ["decision.b", "decision.c"],
                          f"neighbors={ns!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: let neighbor reads see retired keys")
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
    print(f"retired_neighbor_visibility_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
