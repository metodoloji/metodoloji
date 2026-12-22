#!/usr/bin/env python3
"""bench_doctor_remaining_root_anchoring — do the cap, rotate and orphan doctor remedies target the diagnosed project?

    python3 scripts/bench/bench_doctor_remaining_root_anchoring.py --samples docs/experiments/E-438/raw/samples.jsonl
    python3 scripts/bench/bench_doctor_remaining_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the event-log-bound rotate warning carries the plugin anchor and --project-root and clears itself from another cwd
  2. the keys-cap unset warning carries the anchor and --project-root and its command clears the warning from another cwd
  3. the alerts-cap consume warning carries the anchor and --project-root and its command clears the warning from another cwd
  4. the orphan-record key unset warning carries the anchor and --project-root and its command clears the warning from another cwd
  5. every warning command across cap, rotate and orphan surfaces carries the anchor and the diagnosed root
  6. running those remedies writes nothing into the caller's cwd
  7. preserved invariant: a healthy board emits no warning command and stays read-only
  8. preserved invariant: the E-437 doctor and E-435/E-436 orient commands stay anchored and project-rooted

`--broken` makes _doctor_board_cmd ignore project_root, restoring the
pre-fix plugin-anchored cap/rotate/orphan commands that target the caller's cwd
board.

The metric is `doctor_remaining_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))
sys.path.insert(0, str(ROOT / "hooks" / "scripts"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402
import orient  # noqa: E402

THRESHOLD = "doctor_remaining_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "the event-log-bound rotate warning carries the plugin anchor and --project-root and clears itself from another cwd",
    "the keys-cap unset warning carries the anchor and --project-root and its command clears the warning from another cwd",
    "the alerts-cap consume warning carries the anchor and --project-root and its command clears the warning from another cwd",
    "the orphan-record key unset warning carries the anchor and --project-root and its command clears the warning from another cwd",
    "every warning command across cap, rotate and orphan surfaces carries the anchor and the diagnosed root",
    "running those remedies writes nothing into the caller's cwd",
    "preserved invariant: a healthy board emits no warning command and stays read-only",
    "preserved invariant: the E-437 doctor and E-435/E-436 orient commands stay anchored and project-rooted",
)

_BROKEN = False
_ORIG_CMD = diag._doctor_board_cmd
_ANCHOR = str(ROOT / "hooks" / "scripts" / "blackboard.py")


def _broken_board_cmd(*args: str, project_root: str | None = None) -> str:
    return _ORIG_CMD(*args, project_root=None)


def _install_control():
    diag._doctor_board_cmd = _broken_board_cmd if _BROKEN else _ORIG_CMD


def _warnings(root) -> list[str]:
    doc = bb.doctor(str(root))
    return list(doc.get("warnings") or []) + list(doc.get("signal_warnings") or [])


def _find_warning(root, needle: str) -> str:
    hits = [w for w in _warnings(root) if needle in w]
    if len(hits) != 1:
        raise AssertionError(f"expected one {needle!r} warning, got {hits!r}")
    return hits[0]


def _commands(text: str) -> list[str]:
    return re.findall(r"`([^`]+)`", text)


def _run(command: str, cwd=None) -> dict:
    proc = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd) if cwd else None,
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    return {"rc": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip()}


def _acked(proc: dict) -> bool:
    try:
        return proc["rc"] == 0 and json.loads(proc["stdout"]).get("ok") is True
    except Exception:
        return False


def _elsewhere(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _make_rotate(root) -> None:
    bb.write_key(str(root), "k", "v")
    events = pathlib.Path(bb.board_paths(str(root))["events"])
    with events.open("a", encoding="utf-8") as fh:
        for i in range(bb.MAX_EVENTS - 1):
            fh.write(json.dumps({"event": "tag", "tag": f"t{i}", "ts": 1}) + "\n")


def _make_keys_cap(root) -> None:
    for i in range(bb.MAX_KEYS - 4):
        bb.write_key(str(root), f"k{i:03d}", "x")


def _make_alerts_cap(root) -> None:
    for i in range(bb.MAX_ALERTS):
        bb.post_alert(str(root), "session", "info", f"bat{i:03d}")


def _make_orphan(root) -> None:
    bb.write_key(str(root), "E-999", "x")


def _check_clear(root, needle: str, maker, expected_prefix: str):
    maker(root)
    warning = _find_warning(root, needle)
    commands = _commands(warning)
    cwd = _elsewhere(root)
    proc = _run(commands[0], cwd=cwd) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (len(commands) == 1 and _acked(proc)
          and _ANCHOR in commands[0]
          and f"--project-root {root}" in commands[0]
          and commands[0].startswith(expected_prefix)
          and not [w for w in _warnings(root) if needle in w]
          and not (cwd / ".metodoloji").exists())
    return ok, f"warning={warning!r} proc={proc}"


def _probe_rotate(root):
    return _check_clear(root, "event log at bound", _make_rotate,
                        "python3 " + _ANCHOR + " rotate ")


def _probe_keys_cap(root):
    return _check_clear(root, "the next write evicts", _make_keys_cap,
                        "python3 " + _ANCHOR + " unset ")


def _probe_alerts_cap(root):
    return _check_clear(root, "the next alert evicts", _make_alerts_cap,
                        "python3 " + _ANCHOR + " consume ")


def _probe_orphan(root):
    return _check_clear(root, "names a record with no file on disk",
                        _make_orphan, "python3 " + _ANCHOR + " unset ")


def _probe_all_commands_root(root):
    cases = []
    for name, maker in (("rotate", _make_rotate), ("keys", _make_keys_cap),
                        ("alerts", _make_alerts_cap),
                        ("orphan", _make_orphan)):
        case = pathlib.Path(root) / name
        case.mkdir()
        maker(case)
        cases.append(case)
    checked = 0
    missing = []
    for case in cases:
        warnings = [w for w in _warnings(case)
                    if any(needle in w for needle in (
                        "event log at bound", "the next write evicts",
                        "the next alert evicts", "names a record with no file on disk"))]
        if not warnings:
            missing.append((str(case), "no warning produced"))
        for warning in warnings:
            for command in _commands(warning):
                checked += 1
                if _ANCHOR not in command or f"--project-root {case}" not in command:
                    missing.append((str(case), command))
    ok = checked >= 4 and not missing
    return ok, f"checked={checked} missing={missing}"


def _probe_cwd_clean(root):
    board = pathlib.Path(root) / "board"
    board.mkdir()
    _make_alerts_cap(board)
    warning = _find_warning(board, "the next alert evicts")
    commands = _commands(warning)
    cwd = _elsewhere(root)
    proc = _run(commands[0], cwd=cwd) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    ok = len(commands) == 1 and _acked(proc) and not (cwd / ".metodoloji").exists()
    return ok, f"proc={proc} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_healthy(root):
    bb.write_key(str(root), "k", "v")
    events = pathlib.Path(bb.board_paths(str(root))["events"])
    before = events.read_bytes()
    doc = bb.doctor(str(root))
    after = events.read_bytes()
    commands = [c for w in (doc.get("warnings") or []) for c in _commands(w)]
    ok = (doc["verdict"] == "HEALTHY" and not doc.get("warnings")
          and not commands and before == after)
    return ok, f"verdict={doc['verdict']} commands={commands} readonly={before == after}"


def _probe_preserved_invariants(root):
    stale = pathlib.Path(root) / "stale"
    stale.mkdir()
    bb.write_key(str(stale), "status", "complete", type_="state")
    bb.write_key(str(stale), "ux.mailjs", "discovery started")
    bb.set_hot(str(stale), "ux.mailjs")
    doctor_steps = [s for s in orient.build(stale).get("next_steps") or []
                    if "board focus says 'complete'" in s]
    dcmds = _commands(doctor_steps[0]) if len(doctor_steps) == 1 else []
    focus = pathlib.Path(root) / "focus"
    focus.mkdir()
    bb.write_key(str(focus), "story.1", "working", type_="state", hot=True)
    bb.write_key(str(focus), "status", "complete", type_="state")
    fcmds = _commands(_find_warning(focus, "focus says 'complete'"))
    hand = pathlib.Path(root) / "hand"
    hand.mkdir()
    bb.post_handoff(str(hand), "ux", "prd.mailjs", "note")
    peek = orient.handoff_digest(hand)["waiting"]["ux"]["peek"]
    ok = (len(dcmds) == 1 and f"--project-root {stale}" in dcmds[0]
          and len(fcmds) == 1 and f"--project-root {focus}" in fcmds[0]
          and peek.startswith("python3 " + _ANCHOR + " ")
          and f"--project-root {hand}" in peek)
    return ok, f"orient={dcmds} doctor={fcmds} peek={peek!r}"


PROBES = (
    _probe_rotate,
    _probe_keys_cap,
    _probe_alerts_cap,
    _probe_orphan,
    _probe_all_commands_root,
    _probe_cwd_clean,
    _probe_healthy,
    _probe_preserved_invariants,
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
    try:
        for name, probe in zip(PROBE_NAMES, PROBES):
            root = pathlib.Path(tempfile.mkdtemp(prefix="doctor-rem-root-"))
            try:
                ok, detail = probe(root)
                records.append({"check": name, "ok": bool(ok), "detail": detail,
                                "impl": "broken" if _BROKEN else "product"})
            except Exception as exc:
                records.append({"check": name, "ok": False,
                                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                                "impl": "broken" if _BROKEN else "product"})
            finally:
                shutil.rmtree(root, ignore_errors=True)
    finally:
        diag._doctor_board_cmd = _ORIG_CMD
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"doctor_remaining_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
