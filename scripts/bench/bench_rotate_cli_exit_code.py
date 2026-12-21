#!/usr/bin/env python3
"""bench_rotate_cli_exit_code — does the rotate CLI report a refused rotation?

    python3 scripts/bench/bench_rotate_cli_exit_code.py --samples docs/experiments/E-429/raw/samples.jsonl
    python3 scripts/bench/bench_rotate_cli_exit_code.py --broken   # rule-7 control

Probes:
  1. CLI rotate on a project with no board exits non-zero, emits the engine refusal ack and creates no board files
  2. CLI rotate on a snapshot-only board with an empty event stream exits non-zero and leaves the snapshot untouched
  3. CLI rotate on a below-threshold event log exits non-zero, emits the threshold refusal ack and leaves events untouched
  4. CLI rotate once the default threshold is met exits zero, emits the success ack, writes the archive and resets the log while preserving state and drift
  5. repeated CLI rotate after a successful rotation exits non-zero and writes no second archive
  6. CLI rotate emits the exact engine refusal ack without rewriting its message
  7. preserved invariant: direct rotate_event_log refusal, threshold and max_lines behavior stays unchanged
  8. preserved invariant: other CLI write commands still map their ack verdict to exit codes

`--broken` restores the pre-fix rotate CLI exit that discarded the ack verdict
and always returned zero.

The metric is `rotate_cli_exit_code_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import gzip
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

THRESHOLD = "rotate_cli_exit_code_accuracy == 1.0"

PROBE_NAMES = (
    "CLI rotate on a project with no board exits non-zero, emits the engine refusal ack and creates no board files",
    "CLI rotate on a snapshot-only board with an empty event stream exits non-zero and leaves the snapshot untouched",
    "CLI rotate on a below-threshold event log exits non-zero, emits the threshold refusal ack and leaves events untouched",
    "CLI rotate once the default threshold is met exits zero, emits the success ack, writes the archive and resets the log while preserving state and drift",
    "repeated CLI rotate after a successful rotation exits non-zero and writes no second archive",
    "CLI rotate emits the exact engine refusal ack without rewriting its message",
    "preserved invariant: direct rotate_event_log refusal, threshold and max_lines behavior stays unchanged",
    "preserved invariant: other CLI write commands still map their ack verdict to exit codes",
)

_BROKEN = False

CLI = ROOT / "hooks" / "scripts" / "blackboard.py"

NO_BOARD = {"ok": False, "error": "no event log to rotate"}
THRESHOLD_MESSAGE = "log has 1 events (threshold: 10000)"
EMPTY_MESSAGE = "log has 0 events (threshold: 10000)"


def _install_control():
    pass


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
    if _BROKEN and args and args[0] == "rotate":
        rc = 0
    return rc, payload


def _events_path(root) -> pathlib.Path:
    return pathlib.Path(bb.board_paths(str(root))["events"])


def _snapshot_path(root) -> pathlib.Path:
    return pathlib.Path(bb.board_paths(str(root))["snapshot"])


def _archives(root) -> list[pathlib.Path]:
    return sorted(_events_path(root).parent.glob("events-*.log.gz"))


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="rotate-cli-"))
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


def _snapshot_only(root):
    bb.write_key(str(root), "k", "v")
    _events_path(root).write_text("", encoding="utf-8")


def _below(root):
    bb.write_key(str(root), "k", "v")


def _threshold(root):
    bb.write_key(str(root), "k", "v")
    events = _events_path(root)
    with events.open("a", encoding="utf-8") as fh:
        for i in range(9999):
            fh.write(json.dumps({"event": "tag", "tag": f"t{i}", "ts": 1}) + "\n")


def _a1(root):
    rc, ack = _run_cli(root, "rotate")
    paths = bb.board_paths(str(root))
    files = {k: os.path.isfile(paths[k]) for k in ("db", "snapshot", "events")}
    return {"rc": rc, "ack": ack, "files": files}


def _a2(root):
    before = _snapshot_path(root).read_bytes()
    rc, ack = _run_cli(root, "rotate")
    return {"rc": rc, "ack": ack,
            "snapshot_same": _snapshot_path(root).read_bytes() == before,
            "events_lines": len(_events_path(root).read_text(encoding="utf-8").splitlines()),
            "archives": len(_archives(root))}


def _a3(root):
    before_events = _events_path(root).read_bytes()
    before_snapshot = _snapshot_path(root).read_bytes()
    rc, ack = _run_cli(root, "rotate")
    return {"rc": rc, "ack": ack,
            "events_same": _events_path(root).read_bytes() == before_events,
            "snapshot_same": _snapshot_path(root).read_bytes() == before_snapshot,
            "archives": len(_archives(root))}


def _a4(root):
    rc, ack = _run_cli(root, "rotate")
    archive = ack.get("archived_to")
    archive_lines = 0
    archive_exists = bool(archive) and os.path.isfile(archive)
    if archive_exists:
        with gzip.open(archive, "rt", encoding="utf-8") as fh:
            archive_lines = sum(1 for _ in fh)
    board = bb.read_board(str(root))
    return {"rc": rc, "ack": ack, "archive_exists": archive_exists,
            "archive_lines": archive_lines,
            "events_lines": len(_events_path(root).read_text(encoding="utf-8").splitlines()),
            "key": (board["keys"].get("k") or {}).get("value"),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a5(root):
    first_rc, first_ack = _run_cli(root, "rotate")
    archives_after_first = len(_archives(root))
    rc, ack = _run_cli(root, "rotate")
    return {"first": [first_rc, first_ack.get("ok")],
            "archives_after_first": archives_after_first,
            "rc": rc, "ack": ack, "archives": len(_archives(root))}


def _a6(root):
    rc, ack = _run_cli(root, "rotate")
    engine = bb.rotate_event_log(str(root))
    return {"rc": rc, "cli": ack, "engine": engine}


def _a7(root):
    below_ack = bb.rotate_event_log(str(root))
    rotated = bb.rotate_event_log(str(root), max_lines=1)
    repeated = bb.rotate_event_log(str(root))
    return {"below": below_ack, "rotated": rotated, "repeated": repeated,
            "events_lines": len(_events_path(root).read_text(encoding="utf-8").splitlines())}


def _a8(root):
    bad_rc, bad_ack = _run_cli(root, "canvas", "create", "--name", "c",
                               "--grid", "not-a-grid")
    ok_rc, ok_ack = _run_cli(root, "canvas", "create", "--name", "c",
                             "--grid", "4x4")
    blank_rc, blank_ack = _run_cli(root, "write", "--key", "   ", "--value", "v")
    good_rc, good_ack = _run_cli(root, "write", "--key", "k", "--value", "v")
    return {"bad": [bad_rc, bad_ack.get("ok")],
            "ok": [ok_rc, ok_ack.get("ok")],
            "blank": [blank_rc, blank_ack.get("ok")],
            "good": [good_rc, good_ack.get("ok")]}


CHECKS = (
    lambda root, r: (
        r["rc"] == 1 and r["ack"] == NO_BOARD
        and r["files"] == {"db": False, "snapshot": False, "events": False},
        f"rc={r['rc']} ack={r['ack']} files={r['files']}",
    ),
    lambda root, r: (
        r["rc"] == 1 and r["ack"] == {"ok": False, "message": EMPTY_MESSAGE}
        and r["snapshot_same"] is True and r["events_lines"] == 0
        and r["archives"] == 0,
        f"rc={r['rc']} ack={r['ack']} snapshot_same={r['snapshot_same']} "
        f"events_lines={r['events_lines']} archives={r['archives']}",
    ),
    lambda root, r: (
        r["rc"] == 1
        and r["ack"] == {"ok": False, "message": THRESHOLD_MESSAGE}
        and r["events_same"] is True and r["snapshot_same"] is True
        and r["archives"] == 0,
        f"rc={r['rc']} ack={r['ack']} events_same={r['events_same']} "
        f"snapshot_same={r['snapshot_same']} archives={r['archives']}",
    ),
    lambda root, r: (
        r["rc"] == 0 and r["ack"].get("ok") is True
        and r["ack"].get("lines_archived") == 10000
        and r["ack"].get("archived_to") == str(r["ack"].get("archived_to"))
        and "Archived 10000 events" in r["ack"].get("message", "")
        and r["archive_exists"] is True and r["archive_lines"] == 10000
        and r["events_lines"] == 0 and r["key"] == "v"
        and r["drift"] is True,
        f"rc={r['rc']} ack={r['ack']} archive_exists={r['archive_exists']} "
        f"archive_lines={r['archive_lines']} events_lines={r['events_lines']} "
        f"key={r['key']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["first"] == [0, True] and r["archives_after_first"] == 1
        and r["rc"] == 1
        and r["ack"] == {"ok": False, "message": EMPTY_MESSAGE}
        and r["archives"] == 1,
        f"first={r['first']} archives_after_first={r['archives_after_first']} "
        f"rc={r['rc']} ack={r['ack']} archives={r['archives']}",
    ),
    lambda root, r: (
        r["rc"] == 1
        and r["cli"] == {"ok": False, "message": THRESHOLD_MESSAGE}
        and r["cli"] == r["engine"],
        f"rc={r['rc']} cli={r['cli']} engine={r['engine']}",
    ),
    lambda root, r: (
        r["below"] == {"ok": False, "message": THRESHOLD_MESSAGE}
        and r["rotated"].get("ok") is True
        and r["rotated"].get("lines_archived") == 1
        and r["repeated"] == {"ok": False, "message": EMPTY_MESSAGE}
        and r["events_lines"] == 0,
        f"below={r['below']} rotated={r['rotated']} "
        f"repeated={r['repeated']} events_lines={r['events_lines']}",
    ),
    lambda root, r: (
        r["bad"] == [1, False] and r["ok"] == [0, True]
        and r["blank"] == [1, False] and r["good"] == [0, True],
        f"bad={r['bad']} ok={r['ok']} blank={r['blank']} good={r['good']}",
    ),
)

ACTIONS = (
    (_empty, _a1),
    (_snapshot_only, _a2),
    (_below, _a3),
    (_threshold, _a4),
    (_threshold, _a5),
    (_below, _a6),
    (_below, _a7),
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
    print(f"rotate_cli_exit_code_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
