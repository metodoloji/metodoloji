#!/usr/bin/env python3
"""bench_neighbors_relation_filter — does the neighbors relation filter normalize like link?

    python3 scripts/bench/bench_neighbors_relation_filter.py --samples docs/experiments/E-397/raw/samples.jsonl
    python3 scripts/bench/bench_neighbors_relation_filter.py --broken   # rule-7 control

Probes:
  1. a link written with a padded relation stores the trimmed relation and neighbors with that exact relation returns the edge
  2. neighbors with a whitespace-padded relation filter matches the stored edge and returns the same node, relation and direction
  3. neighbors with a whitespace-only relation returns every live neighbor like an omitted relation and an empty string
  4. neighbors with an empty string relation still returns every live neighbor
  5. an exact relation filter still excludes non-matching edges and preserves both out and in directions
  6. a node with two relations returns only the matching edge under a padded filter and both edges under a blank filter
  7. preserved invariant: a retired node returns no neighbors and a retired neighbor is excluded even under a blank or padded relation filter, while a padded node name still resolves
  8. preserved invariant: a blank link relation defaults to related, a duplicate link stays a no-op, neighbors with a padded related filter finds it and a snapshot rebuild keeps doctor drift in sync

`--broken` restores the pre-fix raw relation test so padded filters match no
edge and whitespace-only filters match a relation string that cannot exist.

The metric is `neighbors_relation_filter_accuracy`.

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

THRESHOLD = "neighbors_relation_filter_accuracy == 1.0"

PROBE_NAMES = (
    "a link written with a padded relation stores the trimmed relation and neighbors with that exact relation returns the edge",
    "neighbors with a whitespace-padded relation filter matches the stored edge and returns the same node, relation and direction",
    "neighbors with a whitespace-only relation returns every live neighbor like an omitted relation and an empty string",
    "neighbors with an empty string relation still returns every live neighbor",
    "an exact relation filter still excludes non-matching edges and preserves both out and in directions",
    "a node with two relations returns only the matching edge under a padded filter and both edges under a blank filter",
    "preserved invariant: a retired node returns no neighbors and a retired neighbor is excluded even under a blank or padded relation filter, while a padded node name still resolves",
    "preserved invariant: a blank link relation defaults to related, a duplicate link stays a no-op, neighbors with a padded related filter finds it and a snapshot rebuild keeps doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        bb._relation_filter = lambda relation: relation


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="neighbors-relation-"))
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


def _padded_link(root):
    bb.link(str(root), "a", "b", relation="  owns  ")


def _two_relations(root):
    bb.link(str(root), "a", "b", "owns")
    bb.link(str(root), "a", "c", "blocks")


def _both_directions(root):
    bb.link(str(root), "a", "b", "owns")
    bb.link(str(root), "c", "a", "blocks")
    bb.link(str(root), "a", "d", "owns")


def _retired_graph(root):
    bb.link(str(root), "a", "b", "owns")
    bb.link(str(root), "a", "old", "owns")
    bb.retire(str(root), "old", reason="done")
    bb.link(str(root), "dead", "b", "owns")
    bb.retire(str(root), "dead", reason="done")


def _default_link(root):
    bb.link(str(root), "a", "b", relation="   ")
    bb.link(str(root), "a", "b", relation="related")
    bb.link(str(root), "a", "c", relation="related")


def _a1(root):
    exact = bb.neighbors(str(root), "a", relation="owns")
    return {"links": bb.read_board(str(root))["links"], "exact": exact}


def _a2(root):
    padded = bb.neighbors(str(root), "a", relation="  owns  ")
    exact = bb.neighbors(str(root), "a", relation="owns")
    return {"padded": padded, "exact": exact}


def _a3(root):
    blank = bb.neighbors(str(root), "a", relation="   ")
    omitted = bb.neighbors(str(root), "a")
    empty = bb.neighbors(str(root), "a", relation="")
    return {"blank": blank, "omitted": omitted, "empty": empty}


def _a4(root):
    empty = bb.neighbors(str(root), "a", relation="")
    return {"empty": empty}


def _a5(root):
    owns = bb.neighbors(str(root), "a", relation="owns")
    blocks = bb.neighbors(str(root), "a", relation="blocks")
    inbound = bb.neighbors(str(root), "a", relation=" blocks ")
    return {"owns": owns, "blocks": blocks, "inbound": inbound}


def _a6(root):
    padded = bb.neighbors(str(root), "a", relation="  blocks  ")
    blank = bb.neighbors(str(root), "a", relation="   ")
    return {"padded": padded, "blank": blank}


def _a7(root):
    dead = bb.neighbors(str(root), "dead")
    blank = bb.neighbors(str(root), "a", relation="   ")
    padded = bb.neighbors(str(root), "  a  ", relation="  owns  ")
    retired_padded = bb.neighbors(str(root), "  dead  ", relation="  owns  ")
    return {"dead": dead, "blank": blank, "padded": padded,
            "retired_padded": retired_padded}


def _a8(root):
    before = bb.neighbors(str(root), "a", relation="related")
    bb.link(str(root), "a", "b", relation="related")
    after_dup = bb.neighbors(str(root), "a", relation="related")
    bb.rebuild(str(root))
    rebuilt = bb.neighbors(str(root), "a", relation=" related ")
    return {"before": before, "after_dup": after_dup, "rebuilt": rebuilt,
            "links": bb.read_board(str(root))["links"],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        len(r["links"]) == 1 and r["links"][0]["relation"] == "owns"
        and [n["node"] for n in r["exact"]] == ["b"]
        and r["exact"][0]["relation"] == "owns",
        f"links={r['links']} exact={r['exact']}",
    ),
    lambda root, r: (
        r["padded"] == r["exact"]
        and [n["node"] for n in r["padded"]] == ["b"]
        and r["padded"][0]["relation"] == "owns"
        and r["padded"][0]["direction"] == "out",
        f"padded={r['padded']} exact={r['exact']}",
    ),
    lambda root, r: (
        [n["node"] for n in r["blank"]] == ["b", "c"]
        and r["blank"] == r["omitted"] == r["empty"],
        f"blank={r['blank']} omitted={r['omitted']} empty={r['empty']}",
    ),
    lambda root, r: (
        [n["node"] for n in r["empty"]] == ["b", "c"]
        and all(n["direction"] == "out" for n in r["empty"]),
        f"empty={r['empty']}",
    ),
    lambda root, r: (
        [(n["node"], n["relation"], n["direction"]) for n in r["owns"]]
        == [("b", "owns", "out"), ("d", "owns", "out")]
        and [(n["node"], n["relation"], n["direction"]) for n in r["blocks"]]
        == [("c", "blocks", "in")]
        and r["inbound"] == r["blocks"],
        f"owns={r['owns']} blocks={r['blocks']} inbound={r['inbound']}",
    ),
    lambda root, r: (
        [(n["node"], n["relation"]) for n in r["padded"]] == [("c", "blocks")]
        and sorted((n["node"], n["relation"]) for n in r["blank"])
        == [("b", "owns"), ("c", "blocks")],
        f"padded={r['padded']} blank={r['blank']}",
    ),
    lambda root, r: (
        r["dead"] == []
        and [(n["node"], n["relation"]) for n in r["blank"]] == [("b", "owns")]
        and [(n["node"], n["relation"]) for n in r["padded"]] == [("b", "owns")]
        and r["retired_padded"] == [],
        f"dead={r['dead']} blank={r['blank']} padded={r['padded']} retired_padded={r['retired_padded']}",
    ),
    lambda root, r: (
        len(r["links"]) == 2
        and all(l["relation"] == "related" for l in r["links"])
        and [n["node"] for n in r["before"]] == ["b", "c"]
        and [n["node"] for n in r["after_dup"]] == ["b", "c"]
        and [n["node"] for n in r["rebuilt"]] == ["b", "c"]
        and r["drift"] is True,
        f"links={r['links']} before={r['before']} after_dup={r['after_dup']} rebuilt={r['rebuilt']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_padded_link, _a1),
    (_padded_link, _a2),
    (_two_relations, _a3),
    (_two_relations, _a4),
    (_both_directions, _a5),
    (_two_relations, _a6),
    (_retired_graph, _a7),
    (_default_link, _a8),
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    records = []
    for name, (setup, action), check in zip(PROBE_NAMES, ACTIONS, CHECKS):
        records.append(_probe(name, setup, action, check))
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"neighbors_relation_filter_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
