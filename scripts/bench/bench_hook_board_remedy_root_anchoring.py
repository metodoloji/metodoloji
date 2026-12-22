#!/usr/bin/env python3
"""bench_hook_board_remedy_root_anchoring — do hook-injected blackboard remedies target the project?

    python3 scripts/bench/bench_hook_board_remedy_root_anchoring.py --samples docs/experiments/E-439/raw/samples.jsonl
    python3 scripts/bench/bench_hook_board_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the SessionStart hand-off nudge prints anchored peek and consume commands carrying --project-root
  2. running the SessionStart consume command from another cwd clears the waiting channel and writes nothing there
  3. the mirror current relay note prints anchored peek commands carrying --project-root and the peek runs from another cwd
  4. the mirror stale relay note prints anchored peek and retire commands carrying --project-root
  5. the stop report hand-off nudge prints anchored peek and retire commands carrying --project-root
  6. the stop report stop-channel alert remedy carries the anchor and --project-root and clears the alert from another cwd
  7. the SessionStart scope and session alert remedies carry the anchor and --project-root and session consume clears from another cwd
  8. preserved invariant: quiet surfaces emit no board command and the E-437/E-438 doctor commands stay anchored and rooted

`--broken` makes plugin_board_cmd ignore the project root, restoring the
pre-fix hook-injected commands that target the caller's cwd board.

The metric is `hook_board_remedy_root_anchoring_accuracy`.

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

from modules import audit as audit_mod  # noqa: E402
from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402
from modules import mirror as mir  # noqa: E402
from modules import stop as stop_mod  # noqa: E402
from modules import utils as utils_mod  # noqa: E402

THRESHOLD = "hook_board_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "the SessionStart hand-off nudge prints anchored peek and consume commands carrying --project-root",
    "running the SessionStart consume command from another cwd clears the waiting channel and writes nothing there",
    "the mirror current relay note prints anchored peek commands carrying --project-root and the peek runs from another cwd",
    "the mirror stale relay note prints anchored peek and retire commands carrying --project-root",
    "the stop report hand-off nudge prints anchored peek and retire commands carrying --project-root",
    "the stop report stop-channel alert remedy carries the anchor and --project-root and clears the alert from another cwd",
    "the SessionStart scope and session alert remedies carry the anchor and --project-root and session consume clears from another cwd",
    "preserved invariant: quiet surfaces emit no board command and the E-437/E-438 doctor commands stay anchored and rooted",
)

_BROKEN = False
_ORIG_BOARD_CMD = utils_mod.plugin_board_cmd
_ORIG_STOP_CMD = stop_mod._board_cmd
_ANCHOR = str(ROOT / "hooks" / "scripts" / "blackboard.py")


def _broken_board_cmd(project_root: str, *args: str) -> str:
    return _ORIG_BOARD_CMD("", *args)


def _install_control():
    utils_mod.plugin_board_cmd = _broken_board_cmd if _BROKEN else _ORIG_BOARD_CMD
    stop_mod._board_cmd = _broken_board_cmd if _BROKEN else _ORIG_STOP_CMD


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


def _elsewhere(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _session_start(root) -> str:
    old = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    try:
        return audit_mod.session_start({"cwd": str(root)}).get("additionalContext", "")
    finally:
        if old is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                          text=True, encoding="utf-8", errors="replace",
                          timeout=30, stdin=subprocess.DEVNULL)


def _make_stale_repo(root) -> str:
    path = pathlib.Path(root) / "stale-repo"
    (path / "src").mkdir(parents=True)
    (path / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    record = path / "docs" / "experiments" / "E-900.md"
    record.parent.mkdir(parents=True)
    record.write_text("## Experiment: E-900 — fixture\n"
                      "- **Status:** completed\n"
                      "- **Code Scope:** src/**\n"
                      "- **Decision:** APPROVED — fixture\n", encoding="utf-8")
    _git(path, "init", "-q")
    _git(path, "add", "-A")
    _git(path, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", "baseline")
    bb.post_handoff(str(path), "code-review", "E-900", "stale probe")
    (path / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", "moves")
    return str(path)


def _probe_session_start_handoff(root):
    bb.post_handoff(str(root), "ux", "prd.mailjs", "PRD final — wizard")
    ctx = _session_start(root)
    part = ctx.split("PROACTIVE — hand-off waiting:", 1)[1]
    commands = _commands(part)
    peek = [c for c in commands if " handoffs " in c]
    consume = [c for c in commands if " consume " in c]
    ok = (len(peek) == 1 and len(consume) == 1
          and all(_ANCHOR in c and f"--project-root {root}" in c
                  for c in peek + consume)
          and "--skill ux" in peek[0]
          and "--channel handoff.ux" in consume[0])
    return ok, f"peek={peek} consume={consume}"


def _probe_session_start_consume_clears(root):
    bb.post_handoff(str(root), "ux", "prd.mailjs", "PRD final — wizard")
    part = _session_start(root).split("PROACTIVE — hand-off waiting:", 1)[1]
    consume = [c for c in _commands(part) if " consume " in c]
    cwd = _elsewhere(root)
    proc = _run(consume[0], cwd=cwd) if consume else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (len(consume) == 1 and _acked(proc)
          and not bb.pending_handoffs(str(root), "ux")
          and "PROACTIVE — hand-off waiting" not in _session_start(root)
          and not (cwd / ".metodoloji").exists())
    return ok, f"consume={consume} proc={proc}"


def _probe_mirror_current(root):
    bb.post_handoff(str(root), "dev-story", "story.1-2", "ready")
    note = mir.pending_note(str(root), to="dev-story")
    commands = _commands(note or "")
    peek = [c for c in commands if " handoffs " in c]
    cwd = _elsewhere(root)
    proc = (_run(peek[0].replace("<skill>", "dev-story"), cwd=cwd)
            if peek else {"rc": -1, "stdout": "", "stderr": ""})
    ok = (len(commands) == 1 and _ANCHOR in commands[0]
          and f"--project-root {root}" in commands[0]
          and "--skill <skill>" in commands[0]
          and proc["rc"] == 0 and "story.1-2" in proc["stdout"]
          and not (cwd / ".metodoloji").exists())
    return ok, f"note={note!r} commands={commands} proc={proc}"


def _probe_mirror_stale(root):
    repo = _make_stale_repo(root)
    note = mir.pending_note(repo, to="code-review")
    commands = _commands(note or "")
    retire = [c for c in commands if " handoff-retire " in c]
    peek = [c for c in commands if " handoffs " in c]
    ok = (len(peek) == 1 and len(retire) == 1
          and all(_ANCHOR in c and f"--project-root {repo}" in c
                  for c in peek + retire)
          and "STALE" in (note or ""))
    return ok, f"note={note!r} peek={peek} retire={retire}"


def _probe_stop_handoff(root):
    bb.post_handoff(str(root), "quality-record", "story.1-1", "dev complete")
    report = stop_mod.stop({"cwd": str(root)})
    reason = report.get("reason", "")
    commands = _commands(reason)
    peek = [c for c in commands if " handoffs " in c]
    retire = [c for c in commands if " handoff-retire " in c]
    ok = (len(peek) == 1 and len(retire) == 1
          and all(_ANCHOR in c and f"--project-root {root}" in c
                  for c in peek + retire)
          and "hand-off waiting" in reason)
    return ok, f"peek={peek} retire={retire} reason={reason[:200]!r}"


def _probe_stop_alert(root):
    bb.post_alert(str(root), "stop", "info", "blocked on review")
    report = stop_mod.stop({"cwd": str(root)})
    reason = report.get("reason", "")
    consume = [c for c in _commands(reason) if " consume " in c]
    cwd = _elsewhere(root)
    proc = _run(consume[0], cwd=cwd) if consume else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (len(consume) == 1 and _ANCHOR in consume[0]
          and f"--project-root {root}" in consume[0]
          and "--channel stop" in consume[0]
          and _acked(proc) and not bb.pending_alerts(str(root), "stop")
          and not (cwd / ".metodoloji").exists())
    return ok, f"consume={consume} proc={proc}"


def _probe_session_start_alerts(root):
    bb.post_alert(str(root), "session", "info", "routed notice")
    bb.post_alert(str(root), "scope", "info", "scope outside claim")
    original = audit_mod._scope_debt_is_paid
    audit_mod._scope_debt_is_paid = lambda _root: True
    try:
        ctx = _session_start(root)
    finally:
        audit_mod._scope_debt_is_paid = original
    consume = [c for c in _commands(ctx) if " consume " in c]
    session = [c for c in consume if "--channel session" in c]
    scope = [c for c in consume if "--channel scope" in c]
    cwd = _elsewhere(root)
    proc = _run(session[0], cwd=cwd) if session else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (len(session) == 1 and len(scope) == 1
          and all(_ANCHOR in c and f"--project-root {root}" in c
                  for c in session + scope)
          and _acked(proc) and not bb.pending_alerts(str(root), "session")
          and not (cwd / ".metodoloji").exists())
    return ok, f"session={session} scope={scope} proc={proc}"


def _probe_quiet_and_doctor(root):
    quiet = pathlib.Path(root) / "quiet"
    quiet.mkdir()
    ctx = _session_start(quiet)
    commands = [c for c in _commands(ctx) if "blackboard.py" in c]
    no_handoff_note = mir.pending_note(str(quiet))
    focus = pathlib.Path(root) / "focus"
    focus.mkdir()
    bb.write_key(str(focus), "story.1", "working", type_="state", hot=True)
    bb.write_key(str(focus), "status", "complete", type_="state")
    focus_cmd = _commands(diag._focus_stale_remedy(str(focus)))
    blocked = pathlib.Path(root) / "blocked"
    blocked.mkdir()
    bb.write_key(str(blocked), "story.1", "working", type_="state", hot=True)
    bb.add_tag(str(blocked), "blocked")
    doc = bb.doctor(str(blocked))
    blocked_cmds = [c for w in doc.get("warnings") or [] if "blocked" in w
                    for c in _commands(w)]
    ok = (not commands and no_handoff_note is None
          and len(focus_cmd) == 1 and f"--project-root {focus}" in focus_cmd[0]
          and len(blocked_cmds) == 1
          and f"--project-root {blocked}" in blocked_cmds[0])
    return ok, f"quiet={commands} note={no_handoff_note} focus={focus_cmd} blocked={blocked_cmds}"


PROBES = (
    _probe_session_start_handoff,
    _probe_session_start_consume_clears,
    _probe_mirror_current,
    _probe_mirror_stale,
    _probe_stop_handoff,
    _probe_stop_alert,
    _probe_session_start_alerts,
    _probe_quiet_and_doctor,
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
            root = pathlib.Path(tempfile.mkdtemp(prefix="hook-root-"))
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
        utils_mod.plugin_board_cmd = _ORIG_BOARD_CMD
        stop_mod._board_cmd = _ORIG_STOP_CMD
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"hook_board_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
