#!/usr/bin/env python3
"""bench_orient_board_remedy_anchoring — are orient's board remedies anchored and runnable?

    python3 scripts/bench/bench_orient_board_remedy_anchoring.py --samples docs/experiments/E-435/raw/samples.jsonl
    python3 scripts/bench/bench_orient_board_remedy_anchoring.py --broken   # rule-7 control

Probes:
  1. the status-stale next step prints a backticked plugin-anchored write command with --project-root
  2. running the status-stale command clears status_stale and writes status in-progress with type state
  3. no orient next step prints a bare blackboard command or path-less fragment
  4. the status-stale digest stays read-only until the printed command is run
  5. the hot-dangling next step still prints an anchored runnable hot --clear command
  6. the status-stale command runs from another cwd against the target project
  7. a healthy board emits no status-stale step or board write command
  8. preserved invariant: the E-434 doctor focus-stale remedy stays anchored and runnable

`--broken` restores the pre-fix status-stale text that printed the bare
`blackboard.py write --key status --value in-progress` command without anchor
or project-root.

The metric is `orient_board_remedy_anchoring_accuracy`.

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

THRESHOLD = "orient_board_remedy_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "the status-stale next step prints a backticked plugin-anchored write command with --project-root",
    "running the status-stale command clears status_stale and writes status in-progress with type state",
    "no orient next step prints a bare blackboard command or path-less fragment",
    "the status-stale digest stays read-only until the printed command is run",
    "the hot-dangling next step still prints an anchored runnable hot --clear command",
    "the status-stale command runs from another cwd against the target project",
    "a healthy board emits no status-stale step or board write command",
    "preserved invariant: the E-434 doctor focus-stale remedy stays anchored and runnable",
)

_BROKEN = False
_ORIG_BOARD_CMD = orient._board_cmd
_ANCHOR = str(ROOT / "hooks" / "scripts" / "blackboard.py")


def _legacy_board_cmd(project_root, *args: str) -> str:
    return "blackboard.py " + " ".join(str(a) for a in args)


def _install_control():
    orient._board_cmd = _legacy_board_cmd if _BROKEN else _ORIG_BOARD_CMD


def _steps(root) -> list[str]:
    return list(orient.build(pathlib.Path(root)).get("next_steps") or [])


def _status_steps(root) -> list[str]:
    return [s for s in _steps(root) if "write `" in s or "board focus says" in s]


def _find_step(root, needle: str) -> str:
    hits = [s for s in _steps(root) if needle in s]
    if len(hits) != 1:
        raise AssertionError(f"expected one {needle!r} step, got {hits!r}")
    return hits[0]


def _commands(step: str) -> list[str]:
    return re.findall(r"`([^`]+)`", step)


def _run(command: str, cwd=None, project_root=None) -> dict:
    argv = shlex.split(command)
    if project_root is not None and "--project-root" not in argv:
        argv += ["--project-root", str(project_root)]
    proc = subprocess.run(
        argv, capture_output=True, text=True, timeout=60,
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


def _make_stale(root) -> None:
    bb.write_key(str(root), "status", "complete", type_="state")
    bb.write_key(str(root), "ux.mailjs", "discovery started")
    bb.set_hot(str(root), "ux.mailjs")


def _make_dangling(root) -> None:
    (pathlib.Path(root) / "docs" / "experiments").mkdir(parents=True, exist_ok=True)
    bb.write_key(str(root), "E-001", "in-progress: H-001 x", type_="state")
    bb.write_key(str(root), "status", "in-progress", type_="state")
    bb.set_hot(str(root), "E-001")


def _probe_status_step_shape(root):
    _make_stale(root)
    step = _find_step(root, "board focus says 'complete'")
    commands = _commands(step)
    ok = (len(commands) == 1
          and "ux.mailjs" in step
          and _ANCHOR in commands[0]
          and " write " in commands[0]
          and "--key status" in commands[0]
          and "--value in-progress" in commands[0]
          and "--type state" in commands[0]
          and f"--project-root {root}" in commands[0])
    return ok, f"step={step!r} commands={commands}"


def _probe_status_command_clears(root):
    _make_stale(root)
    command = _commands(_find_step(root, "board focus says 'complete'"))[0]
    proc = _run(command)
    digest = orient.build(pathlib.Path(root))
    entry = bb.read_board(str(root))["keys"].get("status") or {}
    ok = (_acked(proc)
          and digest["board"]["status_stale"] is False
          and not [s for s in digest.get("next_steps") or [] if "board focus says" in s]
          and entry.get("value") == "in-progress"
          and entry.get("type") == "state")
    return ok, f"proc={proc} status_entry={entry} stale={digest['board']['status_stale']}"


def _probe_no_bare_steps(root):
    _make_stale(root)
    dangling = pathlib.Path(root) / "dangling"
    dangling.mkdir()
    _make_dangling(dangling)
    steps = _steps(root) + _steps(dangling)
    commands = [c for s in steps for c in _commands(s)]
    bare = [c for c in commands
            if c.startswith("blackboard.py ") or c.startswith(("write ", "hot "))]
    ok = (len(commands) >= 2
          and not bare
          and all(_ANCHOR in c for c in commands))
    return ok, f"commands={commands} bare={bare}"


def _probe_digest_read_only(root):
    _make_stale(root)
    events_path = pathlib.Path(bb.board_paths(str(root))["events"])
    before = events_path.read_bytes()
    first = orient.build(pathlib.Path(root))
    after_build = events_path.read_bytes()
    command = _commands(_find_step(root, "board focus says 'complete'"))[0]
    proc = _run(command)
    after_run = events_path.read_bytes()
    ok = (before == after_build and after_run != after_build
          and first["board"]["status_stale"] is True and _acked(proc))
    return ok, f"read_only={before == after_build} changed_after_run={after_run != after_build} proc={proc}"


def _probe_hot_dangling(root):
    _make_dangling(root)
    step = _find_step(root, "hot run 'E-001'")
    commands = _commands(step)
    proc = _run(commands[0], project_root=root) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    digest = orient.build(pathlib.Path(root))
    ok = (len(commands) == 1 and _ANCHOR in commands[0]
          and " hot --clear" in commands[0]
          and f"--project-root {root}" in commands[0]
          and _acked(proc)
          and digest["board"]["hot_dangling"] is False
          and digest["board"]["hot"] is None)
    return ok, f"step={step!r} proc={proc} board={digest['board'].get('hot')}"


def _probe_other_cwd(root):
    _make_stale(root)
    command = _commands(_find_step(root, "board focus says 'complete'"))[0]
    elsewhere = pathlib.Path(root) / "elsewhere"
    elsewhere.mkdir()
    proc = _run(command, cwd=elsewhere)
    entry = bb.read_board(str(root))["keys"].get("status") or {}
    ok = (_acked(proc)
          and entry.get("value") == "in-progress"
          and not (elsewhere / ".metodoloji").exists())
    return ok, f"proc={proc} status_entry={entry}"


def _probe_healthy(root):
    bb.write_key(str(root), "k", "v")
    digest = orient.build(pathlib.Path(root))
    steps = digest.get("next_steps") or []
    commands = [c for s in steps for c in _commands(s)]
    ok = (digest["board"]["status_stale"] is False
          and not [s for s in steps if "board focus says" in s]
          and not [c for c in commands if " write --key status" in c])
    return ok, f"steps={steps} commands={commands}"


def _probe_e434_remedy(root):
    bb.write_key(str(root), "story.1", "working", type_="state", hot=True)
    bb.write_key(str(root), "status", "complete", type_="state")
    doc = bb.doctor(str(root))
    hits = [w for w in doc.get("warnings") or [] if "focus says 'complete'" in w]
    warning = hits[0] if len(hits) == 1 else ""
    commands = _commands(warning)
    proc = _run(commands[0], project_root=root) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (len(commands) == 1 and _ANCHOR in commands[0] and _acked(proc)
          and not [w for w in bb.doctor(str(root)).get("warnings") or []
                   if "focus says 'complete'" in w])
    return ok, f"warning={warning!r} proc={proc}"


PROBES = (
    _probe_status_step_shape,
    _probe_status_command_clears,
    _probe_no_bare_steps,
    _probe_digest_read_only,
    _probe_hot_dangling,
    _probe_other_cwd,
    _probe_healthy,
    _probe_e434_remedy,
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
            root = pathlib.Path(tempfile.mkdtemp(prefix="orient-remedy-"))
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
        orient._board_cmd = _ORIG_BOARD_CMD
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"orient_board_remedy_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
