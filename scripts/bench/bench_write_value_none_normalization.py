#!/usr/bin/env python3
"""bench_write_value_none_normalization — does write_key store None as empty text?

    python3 scripts/bench/bench_write_value_none_normalization.py --samples docs/experiments/E-412/raw/samples.jsonl
    python3 scripts/bench/bench_write_value_none_normalization.py --broken   # rule-7 control

Probes:
  1. write_key with value None succeeds and stores the empty string value
  2. write_key with an empty string value stores the empty string value
  3. write_key keeps a whitespace-padded value verbatim without trimming
  4. write_key caps an overlong value at MAX_VALUE_LEN characters
  5. write_key converts a non-string scalar value 5 to the text 5
  6. write_key with a padded or None key is refused or stored under the trimmed key name
  7. overwriting a key written with None with a real value replaces it, and the write event log records the empty then real value
  8. preserved invariant: a key write still routes an update alert to matching subscriptions, a write rebuilds identically from the event log, doctor drift stays in sync, and hot focus on the written key is preserved

`--broken` restores the pre-fix str(value) conversion, so None becomes the
literal key value 'None' instead of the empty string.

The metric is `write_value_none_normalization_accuracy`.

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

THRESHOLD = "write_value_none_normalization_accuracy == 1.0"

PROBE_NAMES = (
    "write_key with value None succeeds and stores the empty string value",
    "write_key with an empty string value stores the empty string value",
    "write_key keeps a whitespace-padded value verbatim without trimming",
    "write_key caps an overlong value at MAX_VALUE_LEN characters",
    "write_key converts a non-string scalar value 5 to the text 5",
    "write_key with a padded or None key is refused or stored under the trimmed key name",
    "overwriting a key written with None with a real value replaces it, and the write event log records the empty then real value",
    "preserved invariant: a key write still routes an update alert to matching subscriptions, a write rebuilds identically from the event log, doctor drift stays in sync, and hot focus on the written key is preserved",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        bb._normalized_key_value = lambda value: str(value)[:bb.MAX_VALUE_LEN]


def _entries(root) -> list[dict]:
    return bb.event_entries(bb.board_paths(str(root)))


def _write_events(root) -> list[dict]:
    return [e for e in _entries(root) if e.get("event") == "write"]


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="write-value-none-"))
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


def _a1(root):
    ack = bb.write_key(str(root), "k", None)
    return {"ack": ack, "keys": bb.read_board(str(root))["keys"],
            "events": _write_events(root)}


def _a2(root):
    ack = bb.write_key(str(root), "k", "")
    return {"ack": ack, "keys": bb.read_board(str(root))["keys"],
            "events": _write_events(root)}


def _a3(root):
    ack = bb.write_key(str(root), "k", "  hi  ")
    return {"ack": ack, "keys": bb.read_board(str(root))["keys"]}


def _a4(root):
    long_value = "v" * (bb.MAX_VALUE_LEN + 100)
    ack = bb.write_key(str(root), "k", long_value)
    return {"ack": ack, "keys": bb.read_board(str(root))["keys"],
            "cap": bb.MAX_VALUE_LEN}


def _a5(root):
    ack = bb.write_key(str(root), "k", 5)
    return {"ack": ack, "keys": bb.read_board(str(root))["keys"]}


def _a6(root):
    padded = bb.write_key(str(root), "  padded  ", "v1")
    refused = bb.write_key(str(root), None, "v2")
    return {"padded": padded, "refused": refused,
            "keys": bb.read_board(str(root))["keys"],
            "events": _write_events(root)}


def _a7(root):
    first = bb.write_key(str(root), "k", None)
    second = bb.write_key(str(root), "k", "real")
    return {"first": first, "second": second,
            "keys": bb.read_board(str(root))["keys"],
            "events": _write_events(root)}


def _a8(root):
    bb.subscribe(str(root), "w", "k", channel="notes")
    first = bb.write_key(str(root), "k", "v1", hot=True)
    second = bb.write_key(str(root), "k", "v2")
    before = bb.read_board(str(root))
    bb.rebuild(str(root))
    after = bb.read_board(str(root))
    return {"first": first, "second": second, "before": before,
            "after": after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


CHECKS = (
    lambda root, r: (
        r["ack"] == {"ok": True, "key": "k", "hot": False, "root": str(root)}
        and list(r["keys"]) == ["k"]
        and r["keys"]["k"]["value"] == ""
        and [e["value"] for e in r["events"]] == [""],
        f"ack={r['ack']} keys={r['keys']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True and r["ack"].get("key") == "k"
        and r["keys"]["k"]["value"] == ""
        and [e["value"] for e in r["events"]] == [""],
        f"ack={r['ack']} keys={r['keys']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True
        and r["keys"]["k"]["value"] == "  hi  ",
        f"ack={r['ack']} keys={r['keys']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True
        and r["keys"]["k"]["value"] == "v" * r["cap"]
        and len(r["keys"]["k"]["value"]) == r["cap"],
        f"ack={r['ack']} value_len={len(r['keys'].get('k', {}).get('value', ''))} cap={r['cap']}",
    ),
    lambda root, r: (
        r["ack"].get("ok") is True
        and r["keys"]["k"]["value"] == "5",
        f"ack={r['ack']} keys={r['keys']}",
    ),
    lambda root, r: (
        r["padded"] == {"ok": True, "key": "padded", "hot": False,
                        "root": str(root)}
        and r["refused"] == {"ok": False, "error": "empty key"}
        and list(r["keys"]) == ["padded"]
        and r["keys"]["padded"]["value"] == "v1"
        and [e["key"] for e in r["events"]] == ["padded"],
        f"padded={r['padded']} refused={r['refused']} keys={r['keys']} events={r['events']}",
    ),
    lambda root, r: (
        r["first"].get("ok") is True and r["second"].get("ok") is True
        and r["keys"]["k"]["value"] == "real"
        and [e["value"] for e in r["events"]] == ["", "real"],
        f"first={r['first']} second={r['second']} keys={r['keys']} events={r['events']}",
    ),
    lambda root, r: (
        r["first"].get("ok") is True and r["first"].get("hot") is True
        and r["second"].get("ok") is True
        and r["before"]["hot"] == "k"
        and r["before"]["keys"]["k"]["value"] == "v2"
        and [(a["channel"], a["text"]) for a in r["before"]["alerts"]] == [
            ("notes", "key 'k' updated (note)"),
        ]
        and r["after"]["keys"] == r["before"]["keys"]
        and r["after"]["alerts"] == r["before"]["alerts"]
        and r["after"]["subscriptions"] == r["before"]["subscriptions"]
        and r["after"]["hot"] == "k"
        and r["drift"] is True,
        f"first={r['first']} second={r['second']} before={r['before']} after={r['after']} drift={r['drift']}",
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
    (_empty, _a8),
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
    print(f"write_value_none_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
