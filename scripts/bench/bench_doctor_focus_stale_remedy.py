#!/usr/bin/env python3
"""bench_doctor_focus_stale_remedy — does the focus-stale warning print a runnable anchored write?

    python3 scripts/bench/bench_doctor_focus_stale_remedy.py --samples docs/experiments/E-434/raw/samples.jsonl
    python3 scripts/bench/bench_doctor_focus_stale_remedy.py --broken   # rule-7 control

Probes:
  1. the focus-stale warning names the hot key and complete bridge status and prints a backticked plugin-anchored write command
  2. running the emitted command clears the focus-stale warning and writes status in-progress with type state
  3. the emitted command keeps the hot focus and leaves the event stream replayable (refresh + rebuild in sync)
  4. the warning prints no bare write fragment (`--key ...` without a command) and only anchored commands
  5. the pre-fix diagnosis is preserved: focus check status warn before, ok after, healthy board unaffected
  6. retired status never triggers the focus-stale warning or prints a command (E-333)
  7. preserved invariant: a healthy board is read-only and emits no warning command
  8. preserved invariant: the E-433 doctor remedies stay plugin-anchored and runnable

`--broken` restores the pre-fix focus-stale remedy text that printed a bare
`write `--key status --value in-progress`` fragment with no anchor.

The metric is `doctor_focus_stale_remedy_accuracy`.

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

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402

THRESHOLD = "doctor_focus_stale_remedy_accuracy == 1.0"

PROBE_NAMES = (
    "the focus-stale warning names the hot key and complete bridge status and prints a backticked plugin-anchored write command",
    "running the emitted command clears the focus-stale warning and writes status in-progress with type state",
    "the emitted command keeps the hot focus and leaves the event stream replayable (refresh + rebuild in sync)",
    "the warning prints no bare write fragment (`--key ...` without a command) and only anchored commands",
    "the pre-fix diagnosis is preserved: focus check status warn before, ok after, healthy board unaffected",
    "retired status never triggers the focus-stale warning or prints a command (E-333)",
    "preserved invariant: a healthy board is read-only and emits no warning command",
    "preserved invariant: the E-433 doctor remedies stay plugin-anchored and runnable",
)

_BROKEN = False
_ORIG_FOCUS = diag._focus_stale_remedy
_ANCHOR = str(ROOT / "hooks" / "scripts" / "blackboard.py")


def _legacy_focus_remedy() -> str:
    return "write `--key status --value in-progress`"


def _install_control():
    diag._focus_stale_remedy = _legacy_focus_remedy if _BROKEN else _ORIG_FOCUS


def _warnings(root) -> list[str]:
    doc = bb.doctor(str(root))
    return list(doc.get("warnings") or []) + list(doc.get("signal_warnings") or [])


def _find_warning(root, needle: str) -> str:
    hits = [w for w in _warnings(root) if needle in w]
    if len(hits) != 1:
        raise AssertionError(f"expected one {needle!r} warning, got {hits!r}")
    return hits[0]


def _commands(warning: str) -> list[str]:
    return re.findall(r"`([^`]+)`", warning)


def _run(command: str, root, cwd=None) -> dict:
    proc = subprocess.run(
        shlex.split(command) + ["--project-root", str(root)],
        capture_output=True, text=True, timeout=60,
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


def _make_focus_stale(root) -> None:
    bb.write_key(str(root), "story.1", "working", type_="state", hot=True)
    bb.write_key(str(root), "status", "complete", type_="state")


def _probe_warning_shape(root):
    _make_focus_stale(root)
    warning = _find_warning(root, "focus says 'complete'")
    commands = _commands(warning)
    ok = (len(commands) == 1
          and "story.1" in warning and "complete" in warning
          and "readers route on status" in warning
          and _ANCHOR in commands[0]
          and " write " in commands[0]
          and "--key status" in commands[0]
          and "--value in-progress" in commands[0]
          and "--type state" in commands[0])
    return ok, f"warning={warning!r} commands={commands}"


def _probe_command_clears(root):
    _make_focus_stale(root)
    warning = _find_warning(root, "focus says 'complete'")
    commands = _commands(warning)
    proc = _run(commands[0], root) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    after = [w for w in _warnings(root) if "focus says 'complete'" in w]
    entry = bb.read_board(str(root))["keys"].get("status") or {}
    doc = bb.doctor(str(root))
    ok = (len(commands) == 1 and _acked(proc)
          and entry.get("value") == "in-progress"
          and entry.get("type") == "state"
          and not after
          and doc["checks"]["focus"]["status"] == "ok"
          and doc["checks"]["focus"]["bridge_status"] == "in-progress")
    return ok, f"proc={proc} status_entry={entry} after={after} focus={doc['checks']['focus']}"


def _probe_focus_and_replay(root):
    _make_focus_stale(root)
    warning = _find_warning(root, "focus says 'complete'")
    commands = _commands(warning)
    proc = _run(commands[0], root) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    board = bb.read_board(str(root))
    rebuilt = bb.rebuild(str(root))
    after = bb.read_board(str(root))
    ok = (len(commands) == 1 and _acked(proc)
          and board.get("hot") == "story.1"
          and rebuilt.get("ok") is True
          and after.get("keys", {}).get("status", {}).get("value") == "in-progress"
          and after.get("keys", {}).get("status", {}).get("type") == "state"
          and after.get("hot") == "story.1"
          and bb.doctor(str(root))["checks"]["drift"]["in_sync"] is True)
    return ok, f"proc={proc} hot={board.get('hot')} rebuilt={rebuilt} after_status={after.get('keys', {}).get('status')}"


def _probe_no_bare_fragment(root):
    _make_focus_stale(root)
    warning = _find_warning(root, "focus says 'complete'")
    commands = _commands(warning)
    bare = [c for c in commands if not c.startswith("python3 " + _ANCHOR)]
    rest = warning
    for command in commands:
        rest = rest.replace(command, "")
    snippet = "--key status --value in-progress" in rest
    ok = (len(commands) == 1
          and not bare
          and not snippet
          and all(_ANCHOR in c for c in commands))
    return ok, f"commands={commands} bare={bare} bare_snippet={snippet}"


def _probe_diagnosis_preserved(root):
    _make_focus_stale(root)
    doc = bb.doctor(str(root))
    warning = _find_warning(root, "focus says 'complete'")
    commands = _commands(warning)
    proc = _run(commands[0], root) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    after = bb.doctor(str(root))
    healthy = root.parent / (root.name + "-healthy")
    healthy.mkdir()
    bb.write_key(str(healthy), "k", "v")
    clean = bb.doctor(str(healthy))
    ok = (doc["checks"]["focus"]["status"] == "warn"
          and doc["verdict"] == "NEEDS ATTENTION"
          and _acked(proc)
          and after["checks"]["focus"]["status"] == "ok"
          and after["checks"]["focus"]["hot"] == "story.1"
          and clean["verdict"] == "HEALTHY"
          and not clean.get("warnings"))
    return ok, f"before={doc['checks']['focus']} after={after['checks']['focus']} healthy={clean['verdict']}"


def _probe_retired_status(root):
    bb.write_key(str(root), "story.1", "working", type_="state", hot=True)
    bb.write_key(str(root), "status", "complete", type_="state")
    bb.retire(str(root), "status", reason="withdrawn")
    doc = bb.doctor(str(root))
    warnings = [w for w in _warnings(root) if "focus says" in w]
    commands = [c for w in warnings for c in _commands(w)]
    ok = (not warnings and not commands
          and doc["checks"]["focus"]["status"] == "ok"
          and doc["checks"]["focus"]["bridge_status"] == "")
    return ok, f"warnings={warnings} commands={commands} focus={doc['checks']['focus']}"


def _probe_healthy_readonly(root):
    bb.write_key(str(root), "k", "v")
    before = pathlib.Path(bb.board_paths(str(root))["events"]).read_text(encoding="utf-8")
    doc = bb.doctor(str(root))
    after = pathlib.Path(bb.board_paths(str(root))["events"]).read_text(encoding="utf-8")
    commands = [c for w in (doc.get("warnings") or []) + (doc.get("signal_warnings") or [])
                for c in _commands(w)]
    ok = (doc["verdict"] == "HEALTHY" and not doc.get("warnings")
          and not commands and before == after)
    return ok, f"verdict={doc['verdict']} warnings={doc.get('warnings')} commands={commands} readonly={before == after}"


def _probe_e433_remedies(root):
    drift = root / "drift"
    drift.mkdir()
    bb.write_key(str(drift), "kept", "v")
    snap_path = pathlib.Path(bb.board_paths(str(drift))["snapshot"])
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    snap["keys"]["ghost"] = {"value": "x", "type": "note", "updated": 1.0}
    snap_path.write_text(json.dumps(snap), encoding="utf-8")
    warning = _find_warning(drift, "drifts from the event stream")
    commands = _commands(warning)
    proc = _run(commands[0], drift) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    obsolete = diag._stale_handoff_remedy(True)
    current = diag._stale_handoff_remedy(False)
    cmds_old = _commands(obsolete)
    cmds_cur = _commands(current)
    ok = (len(commands) == 1 and _ANCHOR in commands[0] and _acked(proc)
          and bb.doctor(str(drift))["checks"]["drift"]["in_sync"] is True
          and len(cmds_old) == 1 and _ANCHOR in cmds_old[0]
          and "handoff-retire" in cmds_old[0]
          and len(cmds_cur) == 2 and all(_ANCHOR in c for c in cmds_cur)
          and "handoffs" in cmds_cur[0] and "consume" in cmds_cur[1])
    return ok, f"commands={commands} proc={proc} obsolete={cmds_old} current={cmds_cur}"


PROBES = (
    _probe_warning_shape,
    _probe_command_clears,
    _probe_focus_and_replay,
    _probe_no_bare_fragment,
    _probe_diagnosis_preserved,
    _probe_retired_status,
    _probe_healthy_readonly,
    _probe_e433_remedies,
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
            root = pathlib.Path(tempfile.mkdtemp(prefix="doctor-focus-"))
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
        diag._focus_stale_remedy = _ORIG_FOCUS
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"doctor_focus_stale_remedy_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
