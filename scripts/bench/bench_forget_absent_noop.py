#!/usr/bin/env python3
"""bench_forget_absent_noop — is forgetting an absent key a no-op?

    python3 scripts/bench/bench_forget_absent_noop.py --samples docs/experiments/E-386/raw/samples.jsonl
    python3 scripts/bench/bench_forget_absent_noop.py --broken   # rule-7 control

Probes:
  1. forgetting a key never seen before appends no event and returns ok with removed false
  2. repeating forget after a real forget appends no event and returns removed false
  3. forgetting a retired marker without a key body appends one event, drops the marker and a repeat becomes a no-op
  4. forgetting a witness anchor without a key body appends one event and drops the witness
  5. forgetting an absent key leaves unrelated links, keys and timestamps untouched and rebuild drift in sync while event count stays unchanged
  6. forgetting a key that survives only as an orphan link endpoint appends one event and drops its incident links
  7. preserved invariant: protected bridge keys and the hot focus are still refused without an event
  8. preserved invariant: a real forget of a key with body, retired marker, witness and links appends one event, removes every trace and survives snapshot loss via event-log replay with drift in sync

`--broken` disables the absent-key guard so every forget appends a key-forget
event, as the pre-fix path did.

The metric is `forget_absent_noop_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402

THRESHOLD = "forget_absent_noop_accuracy == 1.0"

PROBE_NAMES = (
    "forgetting a key never seen before appends no event and returns ok with removed false",
    "repeating forget after a real forget appends no event and returns removed false",
    "forgetting a retired marker without a key body appends one event, drops the marker and a repeat becomes a no-op",
    "forgetting a witness anchor without a key body appends one event and drops the witness",
    "forgetting an absent key leaves unrelated links, keys and timestamps untouched and rebuild drift in sync while event count stays unchanged",
    "forgetting a key that survives only as an orphan link endpoint appends one event and drops its incident links",
    "preserved invariant: protected bridge keys and the hot focus are still refused without an event",
    "preserved invariant: a real forget of a key with body, retired marker, witness and links appends one event, removes every trace and survives snapshot loss via event-log replay with drift in sync",
)

_BROKEN = False


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="forget-absent-noop-"))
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


def _git_repo(root):
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@e.invalid",
         "-c", "user.name=t", "commit", "-q", "-m", "base"], check=True,
        stdin=subprocess.DEVNULL)


def _with_key(root):
    bb.write_key(str(root), "a", "v")


def _with_retired_marker_only(root):
    bb.write_key(str(root), "r", "v")
    bb.retire(str(root), "r", reason="done")
    bb.forget_key(str(root), "r")
    assert "r" not in bb.retired_map(str(root))


def _with_witness_only(root):
    board = bb._empty_board()
    board["witness"]["w"] = {"commit": "abc", "tree": "def",
                             "scope": "none", "ts": 1.0}
    bb._write_snapshot_atomic(bb.board_paths(str(root)), board)
    assert "w" in bb.witness_map(str(root))
    assert "w" not in bb.read_board(str(root))["keys"]


def _with_retired_marker_body_gone(root):
    bb.write_key(str(root), "r", "v")
    bb.retire(str(root), "r", reason="done")
    # Drop only the key body through the normal cap-free path: forget drops
    # all traces, so recreate the marker through a retire of a ghost target.
    bb.forget_key(str(root), "r")
    bb.retire(str(root), "r", reason="marker only")
    assert "r" in bb.retired_map(str(root)) and "r" not in bb.read_board(str(root))["keys"]


def _with_orphan_link_endpoint(root):
    bb.write_key(str(root), "b", "v")
    bb.link(str(root), "ghost", "b", "relates")


def _with_unrelated_state(root):
    bb.write_key(str(root), "keep", "v")
    bb.write_key(str(root), "b", "v")
    bb.link(str(root), "keep", "b", "relates")


def _with_protected(root):
    bb.write_key(str(root), "hot", "v", hot=True)
    bb.write_key(str(root), "bidx", "v")


def _with_full_trace(root):
    _git_repo(root)
    bb.write_key(str(root), "old", "v")
    bb.write_key(str(root), "b", "v")
    bb.link(str(root), "old", "b", "relates")
    bb.retire(str(root), "old", reason="done")
    bb.write_key(str(root), "old", "v2")
    bb.retire(str(root), "old", reason="done")


def _delta(root, fn):
    mark = _events(root)
    ack = fn()
    return {"delta": _events(root) - mark, "ack": ack}


def _ghost_once(root):
    return _delta(root, lambda: bb.forget_key(str(root), "ghost"))


def _repeated_after_real(root):
    bb.forget_key(str(root), "a")
    return _delta(root, lambda: bb.forget_key(str(root), "a"))


def _retired_marker_only(root):
    mark = _events(root)
    first = bb.forget_key(str(root), "r")
    d1 = _events(root) - mark
    marker_after = "r" in bb.retired_map(str(root))
    mark = _events(root)
    second = bb.forget_key(str(root), "r")
    return {"d1": d1, "first": first, "marker_after": marker_after,
            "second": second, "d2": _events(root) - mark}


def _witness_only(root):
    mark = _events(root)
    ack = bb.forget_key(str(root), "w")
    return {"delta": _events(root) - mark, "ack": ack,
            "witness_after": "w" in bb.witness_map(str(root))}


def _absent_then_rebuild(root):
    board_before = bb.read_board(str(root))
    mark = _events(root)
    ack = bb.forget_key(str(root), "never")
    events_after = _events(root)
    bb.rebuild(str(root))
    board_after = bb.read_board(str(root))
    return {"delta": events_after - mark, "ack": ack,
            "keys_same": sorted(board_after["keys"]) == sorted(board_before["keys"]),
            "links_same": board_after["links"] == board_before["links"],
            "updated_same": board_after["keys"]["keep"]["updated"] == board_before["keys"]["keep"]["updated"],
            "rebuild_same": _events(str(root)) == events_after,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _orphan_link_forget(root):
    mark = _events(root)
    ack = bb.forget_key(str(root), "ghost")
    links = bb.read_board(str(root))["links"]
    return {"delta": _events(root) - mark, "ack": ack,
            "links": len(links)}


def _protected_refused(root):
    mark = _events(root)
    bridge = bb.forget_key(str(root), "status")
    hot = bb.forget_key(str(root), "hot")
    return {"bridge": bridge, "hot": hot, "delta": _events(root) - mark}


def _full_trace(root):
    mark = _events(root)
    ack = bb.forget_key(str(root), "old")
    delta = _events(root) - mark
    board = bb.read_board(str(root))
    snap = pathlib.Path(bb.board_paths(str(root))["snapshot"])
    if snap.exists():
        snap.unlink()
    replayed = bb.read_board(str(root))
    return {"delta": delta, "ack": ack,
            "key_gone": "old" not in board["keys"],
            "retired_gone": "old" not in board["retired"],
            "witness_gone": "old" not in board["witness"],
            "links_gone": not any("old" in (l["a"], l["b"]) for l in board["links"]),
            "replay_key_gone": "old" not in replayed["keys"],
            "replay_retired_gone": "old" not in replayed["retired"],
            "replay_witness_gone": "old" not in replayed["witness"],
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _probes() -> list[dict]:
    return [
        _probe(PROBE_NAMES[0], _with_key, _ghost_once,
               lambda r, res: (res["delta"] == 0
                               and res["ack"].get("ok") is True
                               and res["ack"].get("removed") is False,
                               f"delta={res['delta']} removed={res['ack'].get('removed')!r}")),
        _probe(PROBE_NAMES[1], _with_key, _repeated_after_real,
               lambda r, res: (res["delta"] == 0
                               and res["ack"].get("ok") is True
                               and res["ack"].get("removed") is False,
                               f"delta={res['delta']} removed={res['ack'].get('removed')!r}")),
        _probe(PROBE_NAMES[2], _with_retired_marker_body_gone, _retired_marker_only,
               lambda r, res: (res["d1"] == 1
                               and res["first"].get("ok") is True
                               and res["marker_after"] is False
                               and res["d2"] == 0
                               and res["second"].get("ok") is True,
                               f"d1={res['d1']} marker_after={res['marker_after']} d2={res['d2']}")),
        _probe(PROBE_NAMES[3], _with_witness_only, _witness_only,
               lambda r, res: (res["delta"] == 1
                               and res["ack"].get("ok") is True
                               and res["witness_after"] is False,
                               f"delta={res['delta']} witness_after={res['witness_after']}")),
        _probe(PROBE_NAMES[4], _with_unrelated_state, _absent_then_rebuild,
               lambda r, res: (res["delta"] == 0
                               and res["ack"].get("removed") is False
                               and res["keys_same"] and res["links_same"]
                               and res["updated_same"] and res["rebuild_same"]
                               and res["drift"] is True,
                               f"delta={res['delta']} drift={res['drift']!r}")),
        _probe(PROBE_NAMES[5], _with_orphan_link_endpoint, _orphan_link_forget,
               lambda r, res: (res["delta"] == 1
                               and res["ack"].get("ok") is True
                               and res["links"] == 0,
                               f"delta={res['delta']} links={res['links']}")),
        _probe(PROBE_NAMES[6], _with_protected, _protected_refused,
               lambda r, res: (res["bridge"].get("ok") is False
                               and res["hot"].get("ok") is False
                               and res["delta"] == 0,
                               f"bridge={res['bridge'].get('ok')} hot={res['hot'].get('ok')} delta={res['delta']}")),
        _probe(PROBE_NAMES[7], _with_full_trace, _full_trace,
               lambda r, res: (res["delta"] == 1
                               and res["ack"].get("removed") is True
                               and res["key_gone"] and res["retired_gone"]
                               and res["witness_gone"] and res["links_gone"]
                               and res["replay_key_gone"] and res["replay_retired_gone"]
                               and res["replay_witness_gone"]
                               and res["drift"] is True,
                               f"delta={res['delta']} drift={res['drift']!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: absent-key forget appends key-forget events")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    original_guard = bb._noop_event_guard
    if _BROKEN:
        bb._noop_event_guard = lambda: False
    try:
        results = _probes()
    finally:
        bb._noop_event_guard = original_guard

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
    print(f"forget_absent_noop_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
