#!/usr/bin/env python3
"""bench_tag_blank_selector_refusal — do tag writers refuse blank selectors?

    python3 scripts/bench/bench_tag_blank_selector_refusal.py --samples docs/experiments/E-417/raw/samples.jsonl
    python3 scripts/bench/bench_tag_blank_selector_refusal.py --broken   # rule-7 control

Probes:
  1. remove_tag with an empty, None or whitespace-only tag is refused with an error, appends no event and leaves tags unchanged
  2. remove_tag with a padded existing tag trims the selector, removes the tag and appends one untag event carrying the trimmed tag
  3. remove_tag of a non-blank absent tag still returns ok with absent true and appends no event
  4. preserved invariant: add_tag refuses blank tags and trims padded tags when storing them
  5. CLI tag and untag with a blank tag exit non-zero, emit the refusal ack and append no event
  6. CLI tag and untag with padded real tags exit zero, store and remove the trimmed tag and event payloads carry the trimmed spelling
  7. CLI untag of an absent tag and CLI tag of a duplicate tag still exit zero with their absent and duplicate acks
  8. preserved invariant: blank-tag refusals leave snapshot and event log untouched across a rebuild, and valid add and remove tag calls rebuild identically with doctor drift in sync

`--broken` disables the blank-tag refusal in remove_tag and restores the
always-zero CLI exits for tag and untag.

The metric is `tag_blank_selector_refusal_accuracy`.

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

THRESHOLD = "tag_blank_selector_refusal_accuracy == 1.0"

PROBE_NAMES = (
    "remove_tag with an empty, None or whitespace-only tag is refused with an error, appends no event and leaves tags unchanged",
    "remove_tag with a padded existing tag trims the selector, removes the tag and appends one untag event carrying the trimmed tag",
    "remove_tag of a non-blank absent tag still returns ok with absent true and appends no event",
    "preserved invariant: add_tag refuses blank tags and trims padded tags when storing them",
    "CLI tag and untag with a blank tag exit non-zero, emit the refusal ack and append no event",
    "CLI tag and untag with padded real tags exit zero, store and remove the trimmed tag and event payloads carry the trimmed spelling",
    "CLI untag of an absent tag and CLI tag of a duplicate tag still exit zero with their absent and duplicate acks",
    "preserved invariant: blank-tag refusals leave snapshot and event log untouched across a rebuild, and valid add and remove tag calls rebuild identically with doctor drift in sync",
)

_BROKEN = False

CLI = ROOT / "hooks" / "scripts" / "blackboard.py"


def _install_control():
    if _BROKEN:
        def _legacy_remove_tag(project_root, tag):
            tag = bb._normalized_arg(tag, 100)

            def mut(board):
                if tag not in board["tags"]:
                    return board, {"ok": True, "tag": tag, "absent": True}
                event = {"event": "untag", "tag": tag, "ts": bb.time.time()}
                bb._append_event(bb.board_paths(project_root), event)
                bb._apply_event(board, event)
                return board, {"ok": True, "tag": tag}

            return bb._mutate(project_root, mut)

        bb.remove_tag = _legacy_remove_tag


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
    if _BROKEN:
        # The pre-fix CLI always exited 0 on tag and untag.
        if args and args[0] in ("tag", "untag"):
            proc = type("P", (), {"returncode": 0})()
    return proc.returncode, payload


def _events(root, kind=None) -> list[dict]:
    rows = bb.event_entries(bb.board_paths(str(root)))
    if kind is not None:
        rows = [e for e in rows if e.get("event") == kind]
    return rows


def _with_tags(root):
    bb.add_tag(str(root), "crm")
    bb.add_tag(str(root), "release")


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="tag-blank-refusal-"))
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
    acks = [bb.remove_tag(str(root), bad) for bad in ("", None, "   ")]
    return {"acks": acks, "tags": bb.read_board(str(root))["tags"],
            "events": _events(root)[before:]}


def _a2(root):
    before = len(_events(root))
    ack = bb.remove_tag(str(root), " crm ")
    return {"ack": ack, "tags": bb.read_board(str(root))["tags"],
            "events": _events(root)[before:]}


def _a3(root):
    before = len(_events(root))
    ack = bb.remove_tag(str(root), "missing")
    return {"ack": ack, "tags": bb.read_board(str(root))["tags"],
            "events": _events(root)[before:]}


def _a4(root):
    before = len(_events(root))
    blank = [bb.add_tag(str(root), bad) for bad in ("", None, "   ")]
    padded = bb.add_tag(str(root), " release ")
    return {"blank": blank, "padded": padded,
            "tags": bb.read_board(str(root))["tags"],
            "events": _events(root)[before:]}


def _a5(root):
    before = len(_events(root))
    add_rc, add_ack = _run_cli(root, "tag", "--tag", "")
    add_events = _events(root)[before:]
    untag_rc, untag_ack = _run_cli(root, "untag", "--tag", "   ")
    return {"add": [add_rc, add_ack], "untag": [untag_rc, untag_ack],
            "tags": bb.read_board(str(root))["tags"],
            "events": add_events + _events(root)[before + len(add_events):]}


def _a6(root):
    before = len(_events(root))
    add_rc, add_ack = _run_cli(root, "tag", "--tag", " new ")
    untag_rc, untag_ack = _run_cli(root, "untag", "--tag", " release ")
    return {"add": [add_rc, add_ack], "untag": [untag_rc, untag_ack],
            "tags": bb.read_board(str(root))["tags"],
            "events": _events(root)[before:]}


def _a7(root):
    before = len(_events(root))
    absent_rc, absent_ack = _run_cli(root, "untag", "--tag", "ghost")
    dup_rc, dup_ack = _run_cli(root, "tag", "--tag", "crm")
    return {"absent": [absent_rc, absent_ack], "dup": [dup_rc, dup_ack],
            "tags": bb.read_board(str(root))["tags"],
            "events": _events(root)[before:]}


def _a8(root):
    before = len(_events(root))
    refused = [bb.remove_tag(str(root), bad) for bad in ("", None, "   ")]
    mid = bb.read_board(str(root))
    mid_events = _events(root)[before:]
    added = bb.add_tag(str(root), " fresh ")
    removed = bb.remove_tag(str(root), " crm ")
    board = bb.read_board(str(root))
    bb.rebuild(str(root))
    rebuilt = bb.read_board(str(root))
    return {"refused": refused, "mid": mid, "mid_events": mid_events,
            "added": added, "removed": removed, "board": board,
            "rebuilt": rebuilt,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


ERROR = {"ok": False, "error": "empty tag"}

CHECKS = (
    lambda root, r: (
        r["acks"] == [ERROR, ERROR, ERROR]
        and r["tags"] == ["crm", "release"] and r["events"] == [],
        f"acks={r['acks']} tags={r['tags']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "tag": "crm"}
        and r["tags"] == ["release"]
        and [e["tag"] for e in r["events"]] == ["crm"],
        f"ack={r['ack']} tags={r['tags']} events={r['events']}",
    ),
    lambda root, r: (
        r["ack"] == {"ok": True, "tag": "missing", "absent": True}
        and r["tags"] == ["crm", "release"] and r["events"] == [],
        f"ack={r['ack']} tags={r['tags']} events={r['events']}",
    ),
    lambda root, r: (
        r["blank"] == [ERROR, ERROR, ERROR]
        and r["padded"] == {"ok": True, "tag": "release", "duplicate": True}
        and r["tags"] == ["crm", "release"] and r["events"] == [],
        f"blank={r['blank']} padded={r['padded']} tags={r['tags']} events={r['events']}",
    ),
    lambda root, r: (
        r["add"] == [1, ERROR] and r["untag"] == [1, ERROR]
        and r["tags"] == ["crm", "release"] and r["events"] == [],
        f"add={r['add']} untag={r['untag']} tags={r['tags']} events={r['events']}",
    ),
    lambda root, r: (
        r["add"] == [0, {"ok": True, "tag": "new"}]
        and r["untag"] == [0, {"ok": True, "tag": "release"}]
        and r["tags"] == ["crm", "new"]
        and [e["event"] for e in r["events"]] == ["tag", "untag"]
        and [e["tag"] for e in r["events"]] == ["new", "release"],
        f"add={r['add']} untag={r['untag']} tags={r['tags']} events={r['events']}",
    ),
    lambda root, r: (
        r["absent"] == [0, {"ok": True, "tag": "ghost", "absent": True}]
        and r["dup"] == [0, {"ok": True, "tag": "crm", "duplicate": True}]
        and r["tags"] == ["crm", "release"] and r["events"] == [],
        f"absent={r['absent']} dup={r['dup']} tags={r['tags']} events={r['events']}",
    ),
    lambda root, r: (
        r["refused"] == [ERROR, ERROR, ERROR]
        and r["mid"]["tags"] == ["crm", "release"] and r["mid_events"] == []
        and r["added"] == {"ok": True, "tag": "fresh"}
        and r["removed"] == {"ok": True, "tag": "crm"}
        and r["board"]["tags"] == ["release", "fresh"]
        and r["rebuilt"]["tags"] == r["board"]["tags"]
        and r["drift"] is True,
        f"refused={r['refused']} mid={r['mid']} mid_events={r['mid_events']} "
        f"added={r['added']} removed={r['removed']} board={r['board']} "
        f"rebuilt={r['rebuilt']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_with_tags, _a1),
    (_with_tags, _a2),
    (_with_tags, _a3),
    (_with_tags, _a4),
    (_with_tags, _a5),
    (_with_tags, _a6),
    (_with_tags, _a7),
    (_with_tags, _a8),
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
    print(f"tag_blank_selector_refusal_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
