#!/usr/bin/env python3
"""bench_orient_handoff_peek_anchoring — is orient's hand-off peek anchored and runnable?

    python3 scripts/bench/bench_orient_handoff_peek_anchoring.py --samples docs/experiments/E-436/raw/samples.jsonl
    python3 scripts/bench/bench_orient_handoff_peek_anchoring.py --broken   # rule-7 control

Probes:
  1. the hand-off digest peek is a plugin-anchored blackboard command carrying --skill and --project-root
  2. running the peek prints the waiting hand-off as valid JSON without consuming it
  3. handoff_digest and build stay read-only: the baton survives both peeks until consume
  4. the next step prints the anchored peek rather than a bare blackboard.py fragment
  5. the human-rendered digest prints the anchored peek on the handoff peek line
  6. running the peek from another cwd reads the target project and writes no board state
  7. a board with no waiting hand-off emits no peek and no handoff next step
  8. preserved invariant: the E-435 status-stale and hot-dangling remedies stay anchored and runnable

`--broken` restores the pre-fix bare `blackboard.py handoffs --skill <skill>`
peek string with no plugin path and no --project-root.

The metric is `orient_handoff_peek_anchoring_accuracy`.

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
import orient  # noqa: E402

THRESHOLD = "orient_handoff_peek_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "the hand-off digest peek is a plugin-anchored blackboard command carrying --skill and --project-root",
    "running the peek prints the waiting hand-off as valid JSON without consuming it",
    "handoff_digest and build stay read-only: the baton survives both peeks until consume",
    "the next step prints the anchored peek rather than a bare blackboard.py fragment",
    "the human-rendered digest prints the anchored peek on the handoff peek line",
    "running the peek from another cwd reads the target project and writes no board state",
    "a board with no waiting hand-off emits no peek and no handoff next step",
    "preserved invariant: the E-435 status-stale and hot-dangling remedies stay anchored and runnable",
)

_BROKEN = False
_ORIG_PEEK = orient._board_cmd


def _legacy_board_cmd(project_root, *args: str) -> str:
    if args[:1] == ("handoffs",):
        return "blackboard.py " + " ".join(str(a) for a in args)
    return _ORIG_PEEK(project_root, *args)


def _install_control():
    orient._board_cmd = _legacy_board_cmd if _BROKEN else _ORIG_PEEK


def _steps(root) -> list[str]:
    return list(orient.build(pathlib.Path(root)).get("next_steps") or [])


def _commands(text: str) -> list[str]:
    return re.findall(r"`([^`]+)`", text)


def _run(command: str, cwd=None) -> dict:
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


def _post(root) -> None:
    bb.post_handoff(str(root), "ux", "prd.mailjs", "PRD final — wizard")


def _waiting(root) -> dict:
    return orient.handoff_digest(pathlib.Path(root))["waiting"]


def _probe_peek_shape(root):
    _post(root)
    waiting = _waiting(root)
    peek = waiting.get("ux", {}).get("peek", "")
    anchor = str(ROOT / "hooks" / "scripts" / "blackboard.py")
    ok = (peek.startswith("python3 " + anchor + " ")
          and " handoffs " in peek
          and "--skill ux" in peek
          and f"--project-root {root}" in peek)
    return ok, f"peek={peek!r}"


def _probe_peek_json_preserves(root):
    _post(root)
    peek = _waiting(root)["ux"]["peek"]
    proc = _run(peek)
    parsed = {}
    try:
        parsed = json.loads(proc["stdout"])
    except Exception:
        pass
    ok = (proc["rc"] == 0 and isinstance(parsed.get("handoffs"), list)
          and len(parsed["handoffs"]) == 1
          and "prd.mailjs" in parsed["handoffs"][0].get("text", ""))
    return ok, f"proc={proc} parsed={parsed}"


def _probe_read_only(root):
    _post(root)
    events = pathlib.Path(bb.board_paths(str(root))["events"])
    before = events.read_bytes()
    digest = orient.handoff_digest(pathlib.Path(root))
    after_digest = events.read_bytes()
    built = orient.build(pathlib.Path(root))
    after_build = events.read_bytes()
    still = bb.pending_handoffs(str(root), "ux")
    ok = (before == after_digest == after_build
          and digest["total"] == 1 and built["handoffs"]["total"] == 1
          and len(still) == 1)
    return ok, (f"digest_changed={before != after_digest} "
                f"build_changed={before != after_build} still={len(still)}")


def _probe_next_step(root):
    _post(root)
    hits = [s for s in _steps(root) if "unclaimed hand-off for ux" in s]
    if len(hits) != 1:
        raise AssertionError(f"expected one handoff next step, got {hits!r}")
    commands = _commands(hits[0])
    peek = _waiting(root)["ux"]["peek"]
    ok = (len(commands) == 1
          and commands[0] == peek
          and commands[0].startswith("python3 ")
          and str(ROOT / "hooks" / "scripts" / "blackboard.py") in commands[0]
          and "blackboard.py" not in hits[0].replace(commands[0], ""))
    return ok, f"step={hits[0]!r} commands={commands}"


def _probe_human_output(root):
    _post(root)
    proc = subprocess.run(
        [sys.executable, str(ROOT / "hooks" / "scripts" / "orient.py"),
         "--project-root", str(root)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    peek = _waiting(root)["ux"]["peek"]
    lines = [ln.strip() for ln in proc.stdout.splitlines()
             if ln.strip().startswith("peek:")]
    ok = proc.returncode == 0 and len(lines) == 1 and lines[0] == f"peek: {peek}"
    return ok, f"rc={proc.returncode} lines={lines!r} expected={peek!r}"


def _probe_other_cwd(root):
    _post(root)
    peek = _waiting(root)["ux"]["peek"]
    elsewhere = pathlib.Path(root) / "elsewhere"
    elsewhere.mkdir()
    events = pathlib.Path(bb.board_paths(str(root))["events"])
    before = events.read_bytes()
    proc = _run(peek, cwd=elsewhere)
    after = events.read_bytes()
    ok = (proc["rc"] == 0 and "prd.mailjs" in proc["stdout"]
          and before == after and not (elsewhere / ".metodoloji").exists())
    return ok, f"proc={proc} changed={before != after}"


def _probe_no_waiting(root):
    digest = orient.handoff_digest(pathlib.Path(root))
    built = orient.build(pathlib.Path(root))
    steps = [s for s in (built.get("next_steps") or [])
             if "unclaimed hand-off" in s]
    commands = [c for s in steps for c in _commands(s)]
    ok = (digest.get("waiting") == {} and digest.get("total") == 0
          and not steps and not commands)
    return ok, f"digest={digest} steps={steps} commands={commands}"


def _probe_e435_remedies(root):
    bb.write_key(str(root), "status", "complete", type_="state")
    bb.write_key(str(root), "ux.mailjs", "discovery started")
    bb.set_hot(str(root), "ux.mailjs")
    hits = [s for s in _steps(root) if "board focus says 'complete'" in s]
    commands = _commands(hits[0]) if len(hits) == 1 else []
    proc = _run(commands[0]) if commands else {"rc": -1, "stdout": "", "stderr": ""}
    dangling = pathlib.Path(root) / "dangling"
    dangling.mkdir()
    (dangling / "docs" / "experiments").mkdir(parents=True)
    bb.write_key(str(dangling), "E-001", "in-progress: H-001 x", type_="state")
    bb.write_key(str(dangling), "status", "in-progress", type_="state")
    bb.set_hot(str(dangling), "E-001")
    dhits = [s for s in _steps(dangling) if "hot run 'E-001'" in s]
    dcommands = _commands(dhits[0]) if len(dhits) == 1 else []
    ok = (len(commands) == 1 and _acked(proc)
          and orient.build(pathlib.Path(root))["board"]["status_stale"] is False
          and len(dcommands) == 1
          and "hot --clear" in dcommands[0]
          and f"--project-root {dangling}" in dcommands[0]
          and _acked(_run(dcommands[0])))
    return ok, f"commands={commands} proc={proc} dangling={dcommands}"


PROBES = (
    _probe_peek_shape,
    _probe_peek_json_preserves,
    _probe_read_only,
    _probe_next_step,
    _probe_human_output,
    _probe_other_cwd,
    _probe_no_waiting,
    _probe_e435_remedies,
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
            root = pathlib.Path(tempfile.mkdtemp(prefix="orient-peek-"))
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
        orient._board_cmd = _ORIG_PEEK
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"orient_handoff_peek_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
