#!/usr/bin/env python3
"""bench_doctor_project_root_anchoring — do doctor remedies target the diagnosed project?

    python3 scripts/bench/bench_doctor_project_root_anchoring.py --samples docs/experiments/E-437/raw/samples.jsonl
    python3 scripts/bench/bench_doctor_project_root_anchoring.py --broken   # rule-7 control

Probes:
  1. every doctor warning command carries the plugin anchor and the diagnosed --project-root
  2. the drift rebuild command runs from another cwd and rebuilds the diagnosed project only
  3. the focus-stale write command runs from another cwd and clears the diagnosed board
  4. the blocked-tag untag command runs from another cwd and clears the diagnosed board
  5. the direction-drift link command runs from another cwd and links the diagnosed board
  6. the stale-direction refresh and retire commands carry the root and clear the diagnosed board
  7. the stale-handoff remedy helpers carry the root when given and stay anchored without one
  8. preserved invariant: orient's E-435/E-436 commands stay anchored and project-rooted

`--broken` makes _doctor_board_cmd ignore project_root so doctor prints the
pre-fix plugin-anchored commands that target the caller's cwd board.

The metric is `doctor_project_root_anchoring_accuracy`.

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

THRESHOLD = "doctor_project_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "every doctor warning command carries the plugin anchor and the diagnosed --project-root",
    "the drift rebuild command runs from another cwd and rebuilds the diagnosed project only",
    "the focus-stale write command runs from another cwd and clears the diagnosed board",
    "the blocked-tag untag command runs from another cwd and clears the diagnosed board",
    "the direction-drift link command runs from another cwd and links the diagnosed board",
    "the stale-direction refresh and retire commands carry the root and clear the diagnosed board",
    "the stale-handoff remedy helpers carry the root when given and stay anchored without one",
    "preserved invariant: orient's E-435/E-436 commands stay anchored and project-rooted",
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


def _run(command: str, cwd=None, replacements: dict | None = None) -> dict:
    for old, new in (replacements or {}).items():
        command = command.replace(old, new)
    proc = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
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


def _make_drift(root) -> None:
    bb.write_key(str(root), "kept", "v")
    snap_path = pathlib.Path(bb.board_paths(str(root))["snapshot"])
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    snap["keys"]["ghost"] = {"value": "x", "type": "note", "updated": 1.0}
    snap_path.write_text(json.dumps(snap), encoding="utf-8")


def _make_focus_stale(root) -> None:
    bb.write_key(str(root), "story.1", "working", type_="state", hot=True)
    bb.write_key(str(root), "status", "complete", type_="state")


def _make_blocked(root) -> None:
    bb.write_key(str(root), "story.1", "working", type_="state", hot=True)
    bb.add_tag(str(root), "blocked")


def _make_direction_drift(root) -> None:
    bb.write_key(str(root), "direction", "ship it", type_="direction")
    bb.write_key(str(root), "story.1", "working", type_="state", hot=True)


def _make_stale_direction(root, monkeypatch=None) -> None:
    old = bb.time.time() - 31 * 86400
    real = bb.time.time
    bb.time.time = lambda: old
    try:
        bb.write_key(str(root), "direction", "ship it", type_="direction")
        bb.write_key(str(root), "story.1", "working", type_="state", hot=True)
    finally:
        bb.time.time = real


def _all_warning_commands(root) -> list[str]:
    return [c for w in _warnings(root) for c in _commands(w)]


def _probe_every_command_root(root):
    cases = []
    drift = root / "drift"
    drift.mkdir()
    _make_drift(drift)
    cases.append(drift)
    focus = root / "focus"
    focus.mkdir()
    _make_focus_stale(focus)
    cases.append(focus)
    blocked = root / "blocked"
    blocked.mkdir()
    _make_blocked(blocked)
    cases.append(blocked)
    direction = root / "direction"
    direction.mkdir()
    _make_direction_drift(direction)
    cases.append(direction)
    stale = root / "stale"
    stale.mkdir()
    _make_stale_direction(stale)
    cases.append(stale)
    checked = 0
    missing = []
    for case in cases:
        for command in _all_warning_commands(case):
            checked += 1
            if _ANCHOR not in command or f"--project-root {case}" not in command:
                missing.append((str(case), command))
    ok = checked >= 7 and not missing
    return ok, f"checked={checked} missing={missing}"


def _elsewhere(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _probe_drift_other_cwd(root):
    _make_drift(root)
    warning = _find_warning(root, "drifts from the event stream")
    commands = _commands(warning)
    cwd = _elsewhere(root)
    proc = _run(commands[0], cwd=cwd) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (len(commands) == 1 and _acked(proc)
          and bb.doctor(str(root))["checks"]["drift"]["in_sync"] is True
          and not (cwd / ".metodoloji").exists())
    return ok, f"commands={commands} proc={proc}"


def _probe_focus_other_cwd(root):
    _make_focus_stale(root)
    warning = _find_warning(root, "focus says 'complete'")
    commands = _commands(warning)
    cwd = _elsewhere(root)
    proc = _run(commands[0], cwd=cwd) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    entry = bb.read_board(str(root))["keys"].get("status") or {}
    ok = (len(commands) == 1 and _acked(proc)
          and entry.get("value") == "in-progress"
          and not [w for w in _warnings(root) if "focus says 'complete'" in w]
          and not (cwd / ".metodoloji").exists())
    return ok, f"commands={commands} proc={proc} entry={entry}"


def _probe_blocked_other_cwd(root):
    _make_blocked(root)
    warning = _find_warning(root, "blocked")
    commands = _commands(warning)
    cwd = _elsewhere(root)
    proc = _run(commands[0], cwd=cwd) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (len(commands) == 1 and _acked(proc)
          and "blocked" not in bb.read_board(str(root))["tags"]
          and not [w for w in _warnings(root) if "blocked" in w]
          and not (cwd / ".metodoloji").exists())
    return ok, f"commands={commands} proc={proc}"


def _probe_direction_link_other_cwd(root):
    _make_direction_drift(root)
    warning = _find_warning(root, "direction drift")
    commands = [c for c in _commands(warning) if " link " in c]
    cwd = _elsewhere(root)
    proc = _run(commands[0], cwd=cwd) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (len(commands) == 1 and _acked(proc)
          and bb.doctor(str(root))["checks"]["direction"]["linked_to_hot"] is True
          and not [w for w in _warnings(root) if "direction drift" in w]
          and not (cwd / ".metodoloji").exists())
    return ok, f"commands={commands} proc={proc}"


def _probe_stale_direction_other_cwd(root):
    _make_stale_direction(root)
    warning = _find_warning(root, "direction set but not updated")
    commands = _commands(warning)
    refresh = [c for c in commands if " write " in c]
    retire = [c for c in commands if " handoff-retire " in c]
    cwd = _elsewhere(root)
    ok = (len(refresh) == 1 and len(retire) == 1
          and all(f"--project-root {root}" in c for c in refresh + retire))
    if ok:
        before = bb.read_board(str(root))
        retired = _run(retire[0], cwd=cwd, replacements={"<why>": "obsolete"})
        board = bb.read_board(str(root))
        fresh = _run(refresh[0], cwd=cwd, replacements={"<direction>": "north"})
        after = bb.read_board(str(root))
        ok = (_acked(retired) and _acked(fresh)
              and "direction" in (board.get("retired") or {})
              and after["keys"]["direction"]["value"] == "north"
              and not [w for w in _warnings(root)
                       if "direction set but not updated" in w]
              and not (cwd / ".metodoloji").exists()
              and before.get("keys", {}).get("direction", {}).get("value") == "ship it")
    return ok, f"refresh={refresh} retire={retire}"


def _probe_remedy_helpers(root):
    obsolete = diag._stale_handoff_remedy(True, project_root=root)
    current = diag._stale_handoff_remedy(False, project_root=root)
    focus = diag._focus_stale_remedy(root)
    plain = diag._stale_handoff_remedy(True)
    cmds_old = _commands(obsolete)
    cmds_cur = _commands(current)
    cmds_focus = _commands(focus)
    cmds_plain = _commands(plain)
    ok = (len(cmds_old) == 1 and f"--project-root {root}" in cmds_old[0]
          and len(cmds_cur) == 2
          and all(f"--project-root {root}" in c for c in cmds_cur)
          and len(cmds_focus) == 1 and f"--project-root {root}" in cmds_focus[0]
          and len(cmds_plain) == 1 and _ANCHOR in cmds_plain[0]
          and "--project-root" not in cmds_plain[0])
    return ok, f"obsolete={cmds_old} current={cmds_cur} focus={cmds_focus} plain={cmds_plain}"


def _probe_orient_invariant(root):
    bb.post_handoff(str(root), "ux", "prd.mailjs", "PRD final — wizard")
    peek = orient.handoff_digest(pathlib.Path(root))["waiting"]["ux"]["peek"]
    proc = _run(peek)
    stale = pathlib.Path(root) / "stale"
    stale.mkdir()
    bb.write_key(str(stale), "status", "complete", type_="state")
    bb.write_key(str(stale), "ux.mailjs", "discovery started")
    bb.set_hot(str(stale), "ux.mailjs")
    steps = [s for s in orient.build(stale).get("next_steps") or []
             if "board focus says 'complete'" in s]
    commands = _commands(steps[0]) if len(steps) == 1 else []
    ok = (peek.startswith("python3 " + _ANCHOR + " ")
          and f"--project-root {root}" in peek and _acked(proc)
          and len(commands) == 1
          and f"--project-root {stale}" in commands[0])
    return ok, f"peek={peek!r} proc={proc} commands={commands}"


PROBES = (
    _probe_every_command_root,
    _probe_drift_other_cwd,
    _probe_focus_other_cwd,
    _probe_blocked_other_cwd,
    _probe_direction_link_other_cwd,
    _probe_stale_direction_other_cwd,
    _probe_remedy_helpers,
    _probe_orient_invariant,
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
            root = pathlib.Path(tempfile.mkdtemp(prefix="doctor-root-"))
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
    print(f"doctor_project_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
