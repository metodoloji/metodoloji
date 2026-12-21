#!/usr/bin/env python3
"""bench_unlink_blank_endpoint_refusal — does unlink refuse blank endpoints?

    python3 scripts/bench/bench_unlink_blank_endpoint_refusal.py --samples docs/experiments/E-418/raw/samples.jsonl
    python3 scripts/bench/bench_unlink_blank_endpoint_refusal.py --broken   # rule-7 control

Probes:
  1. unlink with an empty, None or whitespace-only endpoint is refused with an error, appends no event and leaves links unchanged
  2. unlink with one blank endpoint and one real node is refused with no event
  3. unlink with padded real endpoints and a padded relation trims both and removes exactly that relation edge with one event
  4. unlink of a non-blank absent edge remains ok with removed 0 and appends no event
  5. unlink with a blank relation removes every relation between the pair as before
  6. CLI unlink with a blank endpoint exits non-zero, emits the refusal ack and appends no event
  7. CLI unlink of a real edge exits zero, removes it and reports removed 1, and CLI unlink of an absent edge exits zero with removed 0
  8. preserved invariant: blank-endpoint refusals leave snapshot and event log untouched across a rebuild, and valid link/unlink calls replay identically with doctor drift in sync

`--broken` disables the blank-endpoint refusal in unlink and restores the
always-zero CLI exit for unlink.

The metric is `unlink_blank_endpoint_refusal_accuracy`.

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

THRESHOLD = "unlink_blank_endpoint_refusal_accuracy == 1.0"

PROBE_NAMES = (
    "unlink with an empty, None or whitespace-only endpoint is refused with an error, appends no event and leaves links unchanged",
    "unlink with one blank endpoint and one real node is refused with no event",
    "unlink with padded real endpoints and a padded relation trims both and removes exactly that relation edge with one event",
    "unlink of a non-blank absent edge remains ok with removed 0 and appends no event",
    "unlink with a blank relation removes every relation between the pair as before",
    "CLI unlink with a blank endpoint exits non-zero, emits the refusal ack and appends no event",
    "CLI unlink of a real edge exits zero, removes it and reports removed 1, and CLI unlink of an absent edge exits zero with removed 0",
    "preserved invariant: blank-endpoint refusals leave snapshot and event log untouched across a rebuild, and valid link/unlink calls replay identically with doctor drift in sync",
)

_BROKEN = False

CLI = ROOT / "hooks" / "scripts" / "blackboard.py"


def _install_control():
    if _BROKEN:
        def _legacy_unlink(project_root, a, b, relation=None):
            event = {"event": "unlink", "a": bb._normalized_arg(a, 200),
                     "b": bb._normalized_arg(b, 200), "ts": bb.time.time()}
            if not bb._optional_blank(relation):
                event["relation"] = bb._normalized_arg(relation, 50)

            def mut(board):
                has_edge = any(
                    l.get("a") == event["a"] and l.get("b") == event["b"]
                    and (not event.get("relation")
                         or l.get("relation") == event.get("relation"))
                    for l in board.get("links") or [])
                if not has_edge and bb._noop_event_guard():
                    return board, {"ok": True, "removed": 0}
                before = len(board["links"])
                bb._append_event(bb.board_paths(project_root), event)
                bb._apply_event(board, event)
                return board, {"ok": True, "removed": before - len(board["links"])}

            return bb._mutate(project_root, mut)

        bb.unlink = _legacy_unlink


def _run_cli(root, *args) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(CLI), *args, "--project-root", str(root)],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"},
    )
    try:
        payload = json.loads(proc.stdout.strip() or "{}")
    except json.JSONDecodeError:
        payload = {"raw": proc.stdout}
    rc = proc.returncode
    if _BROKEN and args and args[0] == "unlink":
        rc = 0
    return rc, payload


def _events(root, kind=None) -> list[dict]:
    rows = bb.event_entries(bb.board_paths(str(root)))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def _with_links(root):
    bb.link(str(root), "a", "b", relation="owns")
    bb.link(str(root), "a", "b", relation="relates")
    bb.link(str(root), "x", "y", relation="owns")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="unlink-blank-"))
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


def _a1(root):
    before = len(_events(root))
    acks = [bb.unlink(str(root), bad, bad) for bad in ("", None, "   ")]
    return {"acks": acks, "links": bb.read_board(str(root))["links"],
            "events": _events(root)[before:]}


def _a2(root):
    before = len(_events(root))
    acks = [bb.unlink(str(root), "", "b"), bb.unlink(str(root), "a", "   ")]
    return {"acks": acks, "links": bb.read_board(str(root))["links"],
            "events": _events(root)[before:]}


def _a3(root):
    before = len(_events(root))
    ack = bb.unlink(str(root), " a ", " b ", relation=" owns ")
    return {"ack": ack, "links": bb.read_board(str(root))["links"],
            "events": _events(root)[before:]}


def _a4(root):
    before = len(_events(root))
    ack = bb.unlink(str(root), "a", "missing")
    return {"ack": ack, "links": bb.read_board(str(root))["links"],
            "events": _events(root)[before:]}


def _a5(root):
    before = len(_events(root))
    ack = bb.unlink(str(root), "a", "b", relation="   ")
    return {"ack": ack, "links": bb.read_board(str(root))["links"],
            "events": _events(root)[before:]}


def _a6(root):
    before = len(_events(root))
    rc, ack = _run_cli(root, "unlink", "--a", "", "--b", "b")
    return {"rc": rc, "ack": ack, "links": bb.read_board(str(root))["links"],
            "events": _events(root)[before:]}


def _a7(root):
    rc, ack = _run_cli(root, "unlink", "--a", "x", "--b", "y",
                       "--relation", "owns")
    rc_absent, ack_absent = _run_cli(root, "unlink", "--a", "x", "--b", "y",
                                     "--relation", "owns")
    return {"rc": rc, "ack": ack, "rc_absent": rc_absent,
            "ack_absent": ack_absent,
            "links": bb.read_board(str(root))["links"]}


def _a8(root):
    before = len(_events(root))
    refused = bb.unlink(str(root), "", "b")
    mid = bb.read_board(str(root))
    mid_events = _events(root)[before:]
    added = bb.link(str(root), "p", "q", relation="owns")
    removed = bb.unlink(str(root), "p", "q", relation="owns")
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"refused": refused, "mid": mid, "mid_events": mid_events,
            "added": added, "removed": removed, "board": board,
            "rebuilt": rebuilt,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


ERROR = {"ok": False, "error": "unlink needs --a and --b"}

CHECKS = (
    lambda root, r: (
        r["acks"] == [ERROR, ERROR, ERROR]
        and [(l["a"], l["b"], l["relation"]) for l in r["links"]]
        == [("a", "b", "owns"), ("a", "b", "relates"), ("x", "y", "owns")]
        and r["events"] == [],
        f"acks={r['acks']} links={r['links']} events={r['events']}",
    ),
    lambda root, r: (
        r["acks"] == [ERROR, ERROR]
        and len(r["links"]) == 3 and r["events"] == [],
        f"acks={r['acks']} links={r['links']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 1}
        and [(l["a"], l["b"], l["relation"]) for l in r["links"]]
        == [("a", "b", "relates"), ("x", "y", "owns")]
        and len(r["events"]) == 1
        and r["events"][0]["event"] == "unlink"
        and r["events"][0]["a"] == "a" and r["events"][0]["b"] == "b"
        and r["events"][0]["relation"] == "owns",
        f"ack={r['ack']} links={r['links']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 0}
        and len(r["links"]) == 3 and r["events"] == [],
        f"ack={r['ack']} links={r['links']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "removed": 2}
        and [(l["a"], l["b"], l["relation"]) for l in r["links"]]
        == [("x", "y", "owns")]
        and len(r["events"]) == 1
        and "relation" not in r["events"][0],
        f"ack={r['ack']} links={r['links']} events={r['events']}",
    ),
    lambda root, r: (
        r["rc"] == 1 and r["ack"] == ERROR
        and len(r["links"]) == 3 and r["events"] == [],
        f"rc={r['rc']} ack={r['ack']} links={r['links']} events={r['events']}",
    ),
    lambda root, r: (
        r["rc"] == 0 and r["ack"] == {"ok": True, "removed": 1}
        and r["rc_absent"] == 0
        and r["ack_absent"] == {"ok": True, "removed": 0}
        and [(l["a"], l["b"], l["relation"]) for l in r["links"]]
        == [("a", "b", "owns"), ("a", "b", "relates")],
        f"rc={r['rc']} ack={r['ack']} rc_absent={r['rc_absent']} "
        f"ack_absent={r['ack_absent']} links={r['links']}",
    ),
    lambda root, r: (
        r["refused"] == ERROR
        and len(r["mid"]["links"]) == 3 and r["mid_events"] == []
        and r["added"] == {"ok": True, "a": "p", "b": "q",
                           "relation": "owns"}
        and r["removed"] == {"ok": True, "removed": 1}
        and [(l["a"], l["b"], l["relation"]) for l in r["board"]["links"]]
        == [("a", "b", "owns"), ("a", "b", "relates"), ("x", "y", "owns")]
        and r["rebuilt"]["links"] == r["board"]["links"]
        and r["drift"] is True,
        f"refused={r['refused']} mid={r['mid']} mid_events={r['mid_events']} "
        f"added={r['added']} removed={r['removed']} board={r['board']} "
        f"rebuilt={r['rebuilt']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_with_links, _a1),
    (_with_links, _a2),
    (_with_links, _a3),
    (_with_links, _a4),
    (_with_links, _a5),
    (_with_links, _a6),
    (_with_links, _a7),
    (_with_links, _a8),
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
    print(f"unlink_blank_endpoint_refusal_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
