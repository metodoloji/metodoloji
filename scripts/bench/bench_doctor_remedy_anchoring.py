#!/usr/bin/env python3
"""bench_doctor_remedy_anchoring — are every doctor remedy command plugin-anchored and runnable?

    python3 scripts/bench/bench_doctor_remedy_anchoring.py --samples docs/experiments/E-433/raw/samples.jsonl
    python3 scripts/bench/bench_doctor_remedy_anchoring.py --broken   # rule-7 control

Probes:
  1. the drift warning prints a plugin-anchored rebuild command that clears the drift when run
  2. the blocked-tag warning prints a plugin-anchored untag command that clears the tag and warning when run
  3. the stale-direction warning prints a plugin-anchored write refresh command that clears the warning when run
  4. the stale-direction warning prints a plugin-anchored handoff-retire command that retires the direction and clears the warning when run
  5. the direction-drift warning prints a plugin-anchored link command that links hot to direction and clears the warning when run
  6. no doctor remedy prints a bare blackboard subcommand or bare script name
  7. preserved invariant: the E-430 stale-handoff remedy commands stay plugin-anchored and printable
  8. preserved invariant: doctor stays read-only and a healthy board emits no remedy command

`--broken` restores the pre-fix remedy text that printed bare subcommands and a
bare `blackboard.py rebuild`, and dropped the direction retire command.

The metric is `doctor_remedy_anchoring_accuracy`.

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
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402

THRESHOLD = "doctor_remedy_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "the drift warning prints a plugin-anchored rebuild command that clears the drift when run",
    "the blocked-tag warning prints a plugin-anchored untag command that clears the tag and warning when run",
    "the stale-direction warning prints a plugin-anchored write refresh command that clears the warning when run",
    "the stale-direction warning prints a plugin-anchored handoff-retire command that retires the direction and clears the warning when run",
    "the direction-drift warning prints a plugin-anchored link command that links hot to direction and clears the warning when run",
    "no doctor remedy prints a bare blackboard subcommand or bare script name",
    "preserved invariant: the E-430 stale-handoff remedy commands stay plugin-anchored and printable",
    "preserved invariant: doctor stays read-only and a healthy board emits no remedy command",
)

_BROKEN = False
_ORIG_CMD = diag._doctor_board_cmd
_ANCHOR = str(ROOT / "hooks" / "scripts" / "blackboard.py")


def _legacy_cmd(*args: str) -> str:
    if args[:1] == ("rebuild",):
        return "blackboard.py rebuild"
    return " ".join(args)


def _install_control():
    diag._doctor_board_cmd = _legacy_cmd if _BROKEN else _ORIG_CMD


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


def _run(command: str, root, replacements: dict | None = None) -> dict:
    for old, new in (replacements or {}).items():
        command = command.replace(old, new)
    proc = subprocess.run(
        shlex.split(command) + ["--project-root", str(root)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL,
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
    paths = bb.board_paths(str(root))
    snap_path = pathlib.Path(paths["snapshot"])
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    snap["keys"]["ghost"] = {"value": "x", "type": "note", "updated": 1.0}
    snap_path.write_text(json.dumps(snap), encoding="utf-8")


def _make_blocked(root) -> None:
    bb.write_key(str(root), "story.1", "working", type_="state", hot=True)
    bb.add_tag(str(root), "blocked")


def _make_stale_direction(root) -> None:
    real_time = bb.time.time
    old = real_time() - 31 * 86400
    bb.time.time = lambda: old
    try:
        bb.write_key(str(root), "direction", "ship it", type_="direction")
        bb.write_key(str(root), "story.1", "working", type_="state", hot=True)
    finally:
        bb.time.time = real_time


def _make_direction_drift(root) -> None:
    bb.write_key(str(root), "direction", "ship it", type_="direction")
    bb.write_key(str(root), "story.1", "working", type_="state", hot=True)


def _make_fresh_handoff(root) -> None:
    bb.retire(str(root), "E-900", reason="obsolete")
    bb.post_handoff(str(root), "dev-story", "E-900", "probe")


def _probe_drift(root):
    _make_drift(root)
    warning = _find_warning(root, "drifts from the event stream")
    commands = _commands(warning)
    proc = _run(commands[0], root) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    after = [w for w in _warnings(root) if "drifts from the event stream" in w]
    ok = (len(commands) == 1 and _ANCHOR in commands[0]
          and " rebuild" in commands[0] and _acked(proc)
          and bb.doctor(str(root))["checks"]["drift"]["in_sync"] is True
          and not after)
    return ok, f"warning={warning!r} proc={proc} drift_after={bb.doctor(str(root))['checks']['drift']}"


def _probe_blocked(root):
    _make_blocked(root)
    warning = _find_warning(root, "blocked")
    commands = _commands(warning)
    proc = _run(commands[0], root) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    after = [w for w in _warnings(root) if "blocked" in w]
    ok = (len(commands) == 1 and _ANCHOR in commands[0]
          and " untag " in commands[0] and "--tag blocked" in commands[0]
          and _acked(proc) and "blocked" not in bb.read_board(str(root))["tags"]
          and not after)
    return ok, f"warning={warning!r} proc={proc} tags={bb.read_board(str(root))['tags']}"


def _probe_stale_refresh(root):
    _make_stale_direction(root)
    warning = _find_warning(root, "direction set but not updated")
    commands = _commands(warning)
    refresh = [c for c in commands if " write " in c and "--key direction" in c]
    proc = (_run(refresh[0], root, {"<direction>": "north"})
            if refresh else {"rc": -1, "stdout": "", "stderr": ""})
    after = [w for w in _warnings(root) if "direction set but not updated" in w]
    value = (bb.read_board(str(root))["keys"].get("direction") or {}).get("value")
    ok = (len(commands) == 2 and refresh and _ANCHOR in refresh[0]
          and _acked(proc) and "direction" not in (bb.read_board(str(root)).get("retired") or {})
          and value == "north" and not after)
    return ok, f"warning={warning!r} proc={proc} value={value!r} after={after}"


def _probe_stale_retire(root):
    _make_stale_direction(root)
    warning = _find_warning(root, "direction set but not updated")
    commands = _commands(warning)
    retire = [c for c in commands if " handoff-retire " in c]
    proc = (_run(retire[0], root, {"<why>": "obsolete"})
            if retire else {"rc": -1, "stdout": "", "stderr": ""})
    after = [w for w in _warnings(root) if "direction set but not updated" in w]
    retired = bb.read_board(str(root)).get("retired") or {}
    ok = (len(commands) == 2 and retire and _ANCHOR in retire[0]
          and "--retire direction" in retire[0] and "--reason" in retire[0]
          and _acked(proc) and "direction" in retired and not after)
    return ok, f"warning={warning!r} proc={proc} retired={list(retired)} after={after}"


def _probe_direction_drift(root):
    _make_direction_drift(root)
    warning = _find_warning(root, "direction drift")
    commands = _commands(warning)
    link = [c for c in commands if " link " in c]
    proc = (_run(link[0], root) if link else {"rc": -1, "stdout": "", "stderr": ""})
    after = [w for w in _warnings(root) if "direction drift" in w]
    ok = (len(commands) == 2 and link and _ANCHOR in link[0]
          and "--a story.1" in link[0] and "--b direction" in link[0]
          and "--relation informs" in link[0] and _acked(proc)
          and bb.doctor(str(root))["checks"]["direction"]["linked_to_hot"] is True
          and not after)
    return ok, f"warning={warning!r} proc={proc} direction={bb.doctor(str(root))['checks']['direction']} after={after}"


def _probe_no_bare_commands(root):
    _make_drift(root)
    blocked = root / "blocked"
    blocked.mkdir()
    _make_blocked(blocked)
    stale = root / "stale"
    stale.mkdir()
    _make_stale_direction(stale)
    drift = root / "drift"
    drift.mkdir()
    _make_direction_drift(drift)
    texts = []
    for path in (root, blocked, stale, drift):
        for warning in _warnings(path):
            texts.extend(_commands(warning))
    bare = [c for c in texts
            if c.startswith("blackboard.py ") or c.startswith(("rebuild", "untag ", "write ", "link ", "handoff-retire "))]
    ok = (len(texts) >= 5
          and all(_ANCHOR in c for c in texts)
          and not bare)
    return ok, f"commands={texts} bare={bare}"


def _probe_stale_handoff(root):
    _make_fresh_handoff(root)
    # Fresh handoff keeps its waiting warning out of health; the stale-handoff
    # remedy is pinned by shape through the helper's two branches.
    obsolete = diag._stale_handoff_remedy(True)
    current = diag._stale_handoff_remedy(False)
    cmds_old = _commands(obsolete)
    cmds_cur = _commands(current)
    ok = (len(cmds_old) == 1 and _ANCHOR in cmds_old[0]
          and "handoff-retire" in cmds_old[0] and "--retire" in cmds_old[0]
          and len(cmds_cur) == 2 and all(_ANCHOR in c for c in cmds_cur)
          and "handoffs" in cmds_cur[0] and "consume" in cmds_cur[1])
    return ok, f"obsolete={cmds_old} current={cmds_cur}"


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


PROBES = (
    _probe_drift,
    _probe_blocked,
    _probe_stale_refresh,
    _probe_stale_retire,
    _probe_direction_drift,
    _probe_no_bare_commands,
    _probe_stale_handoff,
    _probe_healthy_readonly,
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
            root = pathlib.Path(tempfile.mkdtemp(prefix="doctor-remedy-"))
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
    print(f"doctor_remedy_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
