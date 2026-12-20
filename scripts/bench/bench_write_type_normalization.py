#!/usr/bin/env python3
"""bench_write_type_normalization — does write_key normalize its type like the other kind labels?

    python3 scripts/bench/bench_write_type_normalization.py --samples docs/experiments/E-408/raw/samples.jsonl
    python3 scripts/bench/bench_write_type_normalization.py --broken   # rule-7 control

Probes:
  1. write_key with a padded type stores the trimmed type in the write event and the folded key entry
  2. write_key with a whitespace-only type stores the default note in the event and key entry
  3. write_key with type None stores the default note in the event and key entry
  4. write_key with an overlong padded type stores the first 50 characters of the trimmed type in the event and key entry
  5. a padded decision type surfaces in compact_context memory decision with the exact decision key and preview
  6. a padded tool type stores the exact tool type in the event and entry so it matches the tool label excluded by doctor drift
  7. rewriting an existing decision key with a whitespace-only type stores note and removes it from the compact_context decision bucket
  8. preserved invariant: exact state, decision, fix, procedure and idea types stay unchanged, list_add keys stay list, hot focus and retirement reassertion keep working, a mirror bridge key still lands, and a snapshot rebuild keeps normalized types and doctor drift in sync

`--broken` restores the pre-fix raw-capped type, so padded types keep their
spaces, blank and None types do not default to note and padded typed-memory
keys never reach their compact_context bucket.

The metric is `write_type_normalization_accuracy`.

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

THRESHOLD = "write_type_normalization_accuracy == 1.0"

LONG_TYPE = "  " + "z" * 60 + "  "
CAP50 = "z" * 50

PROBE_NAMES = (
    "write_key with a padded type stores the trimmed type in the write event and the folded key entry",
    "write_key with a whitespace-only type stores the default note in the event and key entry",
    "write_key with type None stores the default note in the event and key entry",
    "write_key with an overlong padded type stores the first 50 characters of the trimmed type in the event and key entry",
    "a padded decision type surfaces in compact_context memory decision with the exact decision key and preview",
    "a padded tool type stores the exact tool type in the event and entry so it matches the tool label excluded by doctor drift",
    "rewriting an existing decision key with a whitespace-only type stores note and removes it from the compact_context decision bucket",
    "preserved invariant: exact state, decision, fix, procedure and idea types stay unchanged, list_add keys stay list, hot focus and retirement reassertion keep working, a mirror bridge key still lands, and a snapshot rebuild keeps normalized types and doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        bb._normalized_key_type = lambda value: str(value)[:50]


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _write_events(root) -> list[dict]:
    return [e for e in _entries(root) if e.get("event") == "write"]


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="write-type-"))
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


def _empty(root):
    pass


def _decision_keys(root):
    bb.write_key(str(root), "decision.exact", "Use JSON", type_="decision")


def _invariant_board(root):
    bb.write_key(str(root), "state.key", "s", type_="state")
    bb.write_key(str(root), "decision.one", "d", type_="decision")
    bb.write_key(str(root), "fix.one", "f", type_="fix")
    bb.write_key(str(root), "procedure.one", "p", type_="procedure")
    bb.write_key(str(root), "idea.one", "i", type_="idea")


def _a1(root):
    bb.write_key(str(root), "k", "v", type_="  state  ")
    board = bb.read_board(str(root))
    return {"entry": board["keys"]["k"], "events": _write_events(root)}


def _a2(root):
    bb.write_key(str(root), "k", "v", type_="   ")
    board = bb.read_board(str(root))
    return {"entry": board["keys"]["k"], "events": _write_events(root)}


def _a3(root):
    bb.write_key(str(root), "k", "v", type_=None)
    board = bb.read_board(str(root))
    return {"entry": board["keys"]["k"], "events": _write_events(root)}


def _a4(root):
    bb.write_key(str(root), "k", "v", type_=LONG_TYPE)
    board = bb.read_board(str(root))
    return {"entry": board["keys"]["k"], "events": _write_events(root)}


def _a5(root):
    bb.write_key(str(root), "decision.padded", "Use SQLite", type_="  decision  ")
    ctx = bb.compact_context(str(root))
    return {"memory": ctx.get("memory"), "board": bb.read_board(str(root))}


def _a6(root):
    bb.write_key(str(root), "last_tool.Edit", "docs/a.md", type_="  tool  ")
    bb.rebuild(str(root))
    board = bb.read_board(str(root))
    return {"entry": board["keys"]["last_tool.Edit"],
            "events": _write_events(root),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a7(root):
    bb.write_key(str(root), "decision.switch", "first", type_="decision")
    before = bb.compact_context(str(root)).get("memory")
    bb.write_key(str(root), "decision.switch", "second", type_="   ")
    after = bb.compact_context(str(root)).get("memory")
    return {"before": before, "after": after,
            "entry": bb.read_board(str(root))["keys"]["decision.switch"]}


def _a8(root):
    bb.list_add(str(root), "todo", "item1")
    bb.write_key(str(root), "hotkey", "hv", type_="state")
    bb.set_hot(str(root), "hotkey")
    hot = bb.read_board(str(root)).get("hot")
    bb.retire(str(root), "state.key", reason="old")
    marked = "state.key" in (bb.retired_map(str(root)) or {})
    bb.write_key(str(root), "state.key", "fresh", type_="state")
    reasserted = "state.key" not in (bb.retired_map(str(root)) or {})
    from modules import mirror as mir
    mir.mirror(str(root), "E-900", "APPROVED", to=None)
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"hot": hot, "marked": marked, "reasserted": reasserted,
            "before": board, "after": after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        r["entry"]["type"] == "state"
        and len(r["events"]) == 1
        and r["events"][0].get("type") == "state"
        and r["events"][0].get("key") == "k",
        f"entry={r['entry']} events={r['events']}",
    ),
    lambda root, r: (
        r["entry"]["type"] == "note"
        and len(r["events"]) == 1
        and r["events"][0].get("type") == "note",
        f"entry={r['entry']} events={r['events']}",
    ),
    lambda root, r: (
        r["entry"]["type"] == "note"
        and len(r["events"]) == 1
        and r["events"][0].get("type") == "note",
        f"entry={r['entry']} events={r['events']}",
    ),
    lambda root, r: (
        r["entry"]["type"] == CAP50
        and len(r["events"]) == 1
        and r["events"][0].get("type") == CAP50,
        f"entry={r['entry']} events={r['events']}",
    ),
    lambda root, r: (
        len(r["memory"].get("decision") or []) == 1
        and r["memory"]["decision"][0]["key"] == "decision.padded"
        and r["memory"]["decision"][0]["preview"] == "Use SQLite"
        and r["memory"]["decision"][0]["updated"]
        == r["board"]["keys"]["decision.padded"]["updated"]
        and r["memory"]["fix"] == [],
        f"memory={r['memory']} board={r['board']['keys']}",
    ),
    lambda root, r: (
        r["entry"]["type"] == "tool"
        and r["events"][0].get("type") == "tool"
        and r["drift"] is True,
        f"entry={r['entry']} events={r['events']} drift={r['drift']}",
    ),
    lambda root, r: (
        [row["key"] for row in r["before"]["decision"]] == ["decision.switch"]
        and r["after"]["decision"] == []
        and r["entry"]["type"] == "note"
        and r["entry"]["value"] == "second",
        f"before={r['before']} after={r['after']} entry={r['entry']}",
    ),
    lambda root, r: (
        r["hot"] == "hotkey"
        and r["marked"] is True and r["reasserted"] is True
        and r["before"]["keys"]["state.key"]["type"] == "state"
        and r["before"]["keys"]["hotkey"]["type"] == "state"
        and r["before"]["keys"]["decision.one"]["type"] == "decision"
        and r["before"]["keys"]["fix.one"]["type"] == "fix"
        and r["before"]["keys"]["procedure.one"]["type"] == "procedure"
        and r["before"]["keys"]["idea.one"]["type"] == "idea"
        and r["before"]["keys"]["todo"]["type"] == "list"
        and r["before"]["keys"]["methodology.last_experiment"]["type"] == "state"
        and r["after"]["keys"] == r["before"]["keys"]
        and r["drift"] is True,
        f"hot={r['hot']} marked={r['marked']} reasserted={r['reasserted']} before={r['before']['keys']} after={r['after']['keys']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_empty, _a1),
    (_empty, _a2),
    (_empty, _a3),
    (_empty, _a4),
    (_empty, _a5),
    (_empty, _a6),
    (_empty, _a7),
    (_invariant_board, _a8),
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
    print(f"write_type_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
