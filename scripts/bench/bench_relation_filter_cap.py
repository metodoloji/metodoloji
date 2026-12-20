#!/usr/bin/env python3
"""bench_relation_filter_cap — does the neighbors relation filter cap like the stored relation?

    python3 scripts/bench/bench_relation_filter_cap.py --samples docs/experiments/E-404/raw/samples.jsonl
    python3 scripts/bench/bench_relation_filter_cap.py --broken   # rule-7 control

Probes:
  1. linking with an over-long relation stores the first 50 characters and neighbors with the exact stored 50-character relation returns the edge
  2. neighbors with the original over-long relation filter matches the stored capped relation and returns the same edge
  3. neighbors with a whitespace-padded over-long relation filter matches the stored capped relation and equals the exact 50-character result
  4. a node with two distinct relations returns only the matching edge under an over-long filter that caps to one of them and returns nothing under a distinct over-long relation
  5. a whitespace-only or empty relation filter still returns every live neighbor of the node
  6. a retired node returns no neighbors and a retired neighbor stays excluded under an over-long filter while a padded node name still resolves
  7. a duplicate link carrying the same over-long relation stays a duplicate no-op and neighbors with the over-long filter returns the single edge
  8. preserved invariant: an exact relation filter still excludes non-matching edges and preserves out and in directions, unlink with the over-long relation removes the stored edge, and a snapshot rebuild keeps event entries and doctor drift in sync

`--broken` restores the pre-fix strip-only relation filter, so an over-long
relation selector never equals the capped stored relation.

The metric is `relation_filter_cap_accuracy`.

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

THRESHOLD = "relation_filter_cap_accuracy == 1.0"

LONG = "r" * 60
CAP50 = "r" * 50
LONG_ALT = "s" * 60
CAP_ALT = "s" * 50

PROBE_NAMES = (
    "linking with an over-long relation stores the first 50 characters and neighbors with the exact stored 50-character relation returns the edge",
    "neighbors with the original over-long relation filter matches the stored capped relation and returns the same edge",
    "neighbors with a whitespace-padded over-long relation filter matches the stored capped relation and equals the exact 50-character result",
    "a node with two distinct relations returns only the matching edge under an over-long filter that caps to one of them and returns nothing under a distinct over-long relation",
    "a whitespace-only or empty relation filter still returns every live neighbor of the node",
    "a retired node returns no neighbors and a retired neighbor stays excluded under an over-long filter while a padded node name still resolves",
    "a duplicate link carrying the same over-long relation stays a duplicate no-op and neighbors with the over-long filter returns the single edge",
    "preserved invariant: an exact relation filter still excludes non-matching edges and preserves out and in directions, unlink with the over-long relation removes the stored edge, and a snapshot rebuild keeps event entries and doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        bb._relation_filter = lambda relation: (
            str(relation).strip() if relation is not None else "")


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="relation-filter-cap-"))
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


def _long_link(root):
    bb.link(str(root), "a", "b", relation=LONG)


def _two_relations(root):
    bb.link(str(root), "a", "b", relation=LONG)
    bb.link(str(root), "a", "c", relation="blocks")


def _both_directions(root):
    bb.link(str(root), "a", "b", relation="owns")
    bb.link(str(root), "c", "a", relation="blocks")
    bb.link(str(root), "a", "d", relation="owns")


def _retired_graph(root):
    bb.link(str(root), "a", "b", relation=LONG)
    bb.link(str(root), "a", "old", relation=LONG)
    bb.retire(str(root), "old", reason="done")
    bb.link(str(root), "dead", "b", relation=LONG)
    bb.retire(str(root), "dead", reason="done")


def _duplicate_long(root):
    bb.link(str(root), "a", "b", relation=LONG)
    bb.link(str(root), "a", "b", relation=LONG)


def _a1(root):
    links = bb.read_board(str(root))["links"]
    return {"links": links,
            "exact": bb.neighbors(str(root), "a", relation=CAP50)}


def _a2(root):
    return {"long": bb.neighbors(str(root), "a", relation=LONG),
            "stored": bb.read_board(str(root))["links"]}


def _a3(root):
    return {"padded": bb.neighbors(str(root), "a", relation="  " + LONG + "  "),
            "exact": bb.neighbors(str(root), "a", relation=CAP50)}


def _a4(root):
    return {"match": bb.neighbors(str(root), "a", relation=LONG),
            "other": bb.neighbors(str(root), "a", relation=LONG_ALT)}


def _a5(root):
    return {"blank": bb.neighbors(str(root), "a", relation="   "),
            "empty": bb.neighbors(str(root), "a", relation=""),
            "omitted": bb.neighbors(str(root), "a")}


def _a6(root):
    return {"dead": bb.neighbors(str(root), "dead"),
            "live": bb.neighbors(str(root), "a", relation=LONG),
            "padded_node": bb.neighbors(str(root), "  a  ", relation=" " + LONG + " "),
            "retired_padded": bb.neighbors(str(root), "  dead  ", relation=LONG)}


def _a7(root):
    before = len(_entries(root))
    ack = bb.link(str(root), "a", "b", relation=LONG)
    delta = len(_entries(root)) - before
    return {"ack": ack, "delta": delta,
            "neighbors": bb.neighbors(str(root), "a", relation=LONG),
            "links": bb.read_board(str(root))["links"]}


def _a8(root):
    owns = bb.neighbors(str(root), "a", relation="owns")
    blocks = bb.neighbors(str(root), "a", relation=" blocks ")
    bb.link(str(root), "x", "y", relation=LONG)
    removed = bb.unlink(str(root), "x", "y", relation=LONG)
    mark = len(_entries(root))
    after = bb.neighbors(str(root), "x", relation=LONG)
    before = len(_entries(root))
    bb.rebuild(str(root))
    return {"owns": owns, "blocks": blocks, "removed": removed,
            "after": after, "delta": before - mark,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"],
            "unlink_events": [e for e in _entries(root)
                              if e.get("event") == "unlink"]}


CHECKS = (
    lambda root, r: (
        len(r["links"]) == 1
        and r["links"][0]["relation"] == CAP50
        and [n["node"] for n in r["exact"]] == ["b"]
        and r["exact"][0]["relation"] == CAP50
        and r["exact"][0]["direction"] == "out",
        f"links={r['links']} exact={r['exact']}",
    ),
    lambda root, r: (
        [n["node"] for n in r["long"]] == ["b"]
        and r["long"][0]["relation"] == CAP50
        and r["long"][0]["direction"] == "out"
        and len(r["stored"]) == 1,
        f"long={r['long']} stored={r['stored']}",
    ),
    lambda root, r: (
        r["padded"] == r["exact"]
        and [n["node"] for n in r["padded"]] == ["b"]
        and r["padded"][0]["relation"] == CAP50,
        f"padded={r['padded']} exact={r['exact']}",
    ),
    lambda root, r: (
        [(n["node"], n["relation"]) for n in r["match"]]
        == [("b", CAP50)]
        and r["other"] == [],
        f"match={r['match']} other={r['other']}",
    ),
    lambda root, r: (
        sorted(n["node"] for n in r["blank"]) == ["b", "c"]
        and r["blank"] == r["omitted"] == r["empty"],
        f"blank={r['blank']} omitted={r['omitted']} empty={r['empty']}",
    ),
    lambda root, r: (
        r["dead"] == []
        and [(n["node"], n["relation"]) for n in r["live"]]
        == [("b", CAP50)]
        and [(n["node"], n["relation"]) for n in r["padded_node"]]
        == [("b", CAP50)]
        and r["retired_padded"] == [],
        f"dead={r['dead']} live={r['live']} padded_node={r['padded_node']} retired_padded={r['retired_padded']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "a": "a", "b": "b",
                     "relation": CAP50, "duplicate": True}
        and r["delta"] == 0 and len(r["links"]) == 1
        and [(n["node"], n["relation"]) for n in r["neighbors"]]
        == [("b", CAP50)],
        f"ack={r['ack']} delta={r['delta']} links={r['links']} neighbors={r['neighbors']}",
    ),
    lambda root, r: (
        [(n["node"], n["relation"], n["direction"]) for n in r["owns"]]
        == [("b", "owns", "out"), ("d", "owns", "out")]
        and [(n["node"], n["relation"], n["direction"]) for n in r["blocks"]]
        == [("c", "blocks", "in")]
        and r["removed"] == {"ok": True, "removed": 1}
        and r["after"] == [] and r["delta"] == 0
        and len(r["unlink_events"]) == 1
        and r["unlink_events"][0].get("relation") == CAP50
        and r["drift"] is True,
        f"owns={r['owns']} blocks={r['blocks']} removed={r['removed']} after={r['after']} delta={r['delta']} unlink_events={r['unlink_events']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_long_link, _a1),
    (_long_link, _a2),
    (_long_link, _a3),
    (_two_relations, _a4),
    (_two_relations, _a5),
    (_retired_graph, _a6),
    (_duplicate_long, _a7),
    (_both_directions, _a8),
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
    print(f"relation_filter_cap_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
