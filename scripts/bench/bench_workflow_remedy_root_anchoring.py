#!/usr/bin/env python3
"""bench_workflow_remedy_root_anchoring — do workflow advisories and refusals name runnable rooted commands?

    python3 scripts/bench/bench_workflow_remedy_root_anchoring.py --samples docs/experiments/E-447/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the active-run advisory names anchored, rooted status, next and complete commands with the real slug
  2. the blocked-run advisory names an anchored, rooted resume command carrying the diagnosed root and slug
  3. a multi-run advisory uses a slug placeholder while keeping every drive command anchored and rooted
  4. the engine no-workflow refusal for a story id names anchored, rooted adopt and list commands
  5. the no-workflow refusal for a non-story slug offers no adopt hint and no unanchored command
  6. running the printed status command from another cwd reads the diagnosed run and leaves the caller cwd empty
  7. running the printed resume command from another cwd lifts the block in the diagnosed run
  8. preserved invariant: the SessionStart workflow offer adopt command stays anchored and rooted, and the advisory stays read-only

`--broken` replaces engine.cli_command with the pre-fix bare workflow.py
command spelling, restoring the non-runnable advisory and refusal prose.

The metric is `workflow_remedy_root_anchoring_accuracy`.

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
sys.path.insert(0, str(ROOT))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from hooks.workflow import advisory as advisory_mod  # noqa: E402
from hooks.workflow import engine as engine_mod  # noqa: E402

THRESHOLD = "workflow_remedy_root_anchoring_accuracy == 1.0"
WORKFLOW = str(ROOT / "hooks" / "scripts" / "workflow.py")
RUN_EXP = str(ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py")

PROBE_NAMES = (
    "the active-run advisory names anchored, rooted status, next and complete commands with the real slug",
    "the blocked-run advisory names an anchored, rooted resume command carrying the diagnosed root and slug",
    "a multi-run advisory uses a slug placeholder while keeping every drive command anchored and rooted",
    "the engine no-workflow refusal for a story id names anchored, rooted adopt and list commands",
    "the no-workflow refusal for a non-story slug offers no adopt hint and no unanchored command",
    "running the printed status command from another cwd reads the diagnosed run and leaves the caller cwd empty",
    "running the printed resume command from another cwd lifts the block in the diagnosed run",
    "preserved invariant: the SessionStart workflow offer adopt command stays anchored and rooted, and the advisory stays read-only",
)

_BROKEN = False
_ORIG_CLI = engine_mod.cli_command


def _broken_cli(project_root: str, *args: str) -> str:
    return "workflow.py " + " ".join(args)


def _install_control():
    engine_mod.cli_command = _broken_cli if _BROKEN else _ORIG_CLI


def _spec() -> dict:
    return {
        "id": "demo",
        "title": "demo flow",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "log.md",
                          "contains": ["A1"]},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "requires": ["a"],
             "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env())
    return {"rc": proc.returncode, "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip()}


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;`") for m in re.findall(
        r"(python3 \S+workflow\.py [^`\n]+?--project-root \S+)", text)]


def _anchored(command: str, root, *verbs: str) -> bool:
    return (command.startswith("python3 " + WORKFLOW + " ")
            and any(f" {v} " in command or command.endswith(f" {v} --project-root {root}")
                    for v in verbs)
            and command.endswith(f"--project-root {root}"))


def _probe_active_advisory(root):
    engine_mod.create(str(root), _spec(), slug="demo")
    line = advisory_mod.peek(str(root))
    commands = _commands(line)
    by_verb = {}
    for verb in ("status", "next", "complete"):
        match = [c for c in commands if f" {verb} --slug demo " in c]
        by_verb[verb] = match[0] if len(match) == 1 else ""
    steps = [s for s in _spec()["stages"] if s["id"] == "a"]
    ok = (bool(steps)
          and all(_anchored(by_verb[v], root, v) for v in by_verb)
          and "--stage <id>" in by_verb["complete"]
          and "workflow.py status|next|complete" not in line
          and "WORKFLOW 'demo' is active" in line)
    return ok, f"line={line!r} by_verb={by_verb}"


def _probe_blocked_advisory(root):
    engine_mod.create(str(root), _spec(), slug="demo")
    engine_mod.block(str(root), "demo", "waiting on GSC access")
    line = advisory_mod.peek(str(root))
    commands = [c for c in _commands(line) if " resume --slug demo " in c]
    command = commands[0] if len(commands) == 1 else ""
    ok = (bool(command) and _anchored(command, root, "resume")
          and "waiting on GSC access" in line
          and "`workflow.py resume`" not in line)
    return ok, f"line={line!r} command={command!r}"


def _probe_multi_run_advisory(root):
    engine_mod.create(str(root), _spec(), slug="one")
    engine_mod.create(str(root), _spec(), slug="two")
    engine_mod.create(str(root), _spec(), slug="three")
    line = advisory_mod.peek(str(root))
    commands = _commands(line)
    match = [c for c in commands if " status --slug <slug> " in c]
    command = match[0] if len(match) == 1 else ""
    ok = (bool(command) and _anchored(command, root, "status")
          and "(+1 more run)" in line
          and all(c.endswith(f"--project-root {root}") for c in commands)
          and len(commands) == 3)
    return ok, f"line={line!r} commands={commands!r}"


def _probe_story_refusal(root):
    result = engine_mod.status(str(root), "S-017")
    error = result.get("error", "")
    adopt = [c for c in _commands(error) if " adopt --story S-017 " in c]
    listing = [c for c in _commands(error) if " list " in c]
    ok = (result.get("ok") is False
          and "no workflow 'S-017'" in error
          and len(adopt) == 1 and _anchored(adopt[0], root, "adopt")
          and len(listing) == 1 and _anchored(listing[0], root, "list")
          and "`workflow.py adopt" not in error
          and "`workflow.py list`" not in error)
    return ok, f"error={error!r} adopt={adopt!r} list={listing!r}"


def _probe_non_story_refusal(root):
    result = engine_mod.status(str(root), "ghost")
    error = result.get("error", "")
    ok = (result.get("ok") is False
          and error == "no workflow 'ghost'."
          and not _commands(error)
          and "adopt" not in error)
    return ok, f"error={error!r}"


def _probe_status_command_runs_elsewhere(root):
    engine_mod.create(str(root), _spec(), slug="demo")
    line = advisory_mod.peek(str(root))
    commands = [c for c in _commands(line) if " status --slug demo " in c]
    command = commands[0] if len(commands) == 1 else ""
    cwd = _cwd_of(root)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    try:
        payload = json.loads(proc["stdout"])
    except Exception:
        payload = {}
    ok = (bool(command) and proc["rc"] == 0
          and payload.get("slug") == "demo"
          and not list(cwd.iterdir()))
    return ok, f"command={command!r} proc={proc} payload={payload} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_resume_command_runs_elsewhere(root):
    engine_mod.create(str(root), _spec(), slug="demo")
    engine_mod.block(str(root), "demo", "waiting")
    line = advisory_mod.peek(str(root))
    commands = [c for c in _commands(line) if " resume --slug demo " in c]
    command = commands[0] if len(commands) == 1 else ""
    cwd = _cwd_of(root)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    state = engine_mod.status(str(root), "demo")
    ok = (bool(command) and proc["rc"] == 0
          and state.get("status") == "active"
          and not list(cwd.iterdir()))
    return ok, f"command={command!r} proc={proc} status={state.get('status')} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_preserved(root):
    stories = pathlib.Path(root) / "docs/development/stories"
    stories.mkdir(parents=True)
    (stories / "S-1.md").write_text(
        "# Story: S-1 — demo\n\n- **Status:** in-progress\n", encoding="utf-8")
    pathlib.Path(root, ".metodoloji").mkdir(exist_ok=True)
    old_env = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    os.environ.pop("OPENHANDS_PROJECT_DIR", None)
    engine_path = str(ROOT / "hooks" / "engine")
    inserted = engine_path not in sys.path
    if inserted:
        sys.path.insert(0, engine_path)
    try:
        from modules import audit as audit_mod
        from modules import blackboard as bb_mod
        saved_handoffs = bb_mod.pending_handoff_channels
        saved_compact = bb_mod.compact_context
        saved_board = bb_mod.read_board
        saved_alerts = bb_mod.pending_alerts
        bb_mod.pending_handoff_channels = lambda _root: {}
        bb_mod.compact_context = lambda _root: {"methodology": {}}
        bb_mod.read_board = lambda _root: {}
        bb_mod.pending_alerts = lambda _root, _channel: []
        try:
            ctx = audit_mod.session_start({"cwd": str(root)})["additionalContext"]
        finally:
            bb_mod.pending_handoff_channels = saved_handoffs
            bb_mod.compact_context = saved_compact
            bb_mod.read_board = saved_board
            bb_mod.pending_alerts = saved_alerts
    finally:
        if old_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old_env
        if inserted and engine_path in sys.path:
            sys.path.remove(engine_path)
    offers = [c for c in _commands(ctx) if " adopt --story S-1 " in c]
    offer = offers[0] if len(offers) == 1 else ""
    engine_mod.create(str(root), _spec(), slug="demo")
    before = sorted(
        (str(p.relative_to(root)), p.read_bytes())
        for p in (root / ".metodoloji/workflow").rglob("*") if p.is_file())
    line = advisory_mod.peek(str(root))
    after = sorted(
        (str(p.relative_to(root)), p.read_bytes())
        for p in (root / ".metodoloji/workflow").rglob("*") if p.is_file())
    ok = (bool(offer) and _anchored(offer, root, "adopt")
          and bool(line) and before == after)
    return ok, f"offer={offer!r} line={line!r} read_only={before == after}"


PROBES = (
    _probe_active_advisory,
    _probe_blocked_advisory,
    _probe_multi_run_advisory,
    _probe_story_refusal,
    _probe_non_story_refusal,
    _probe_status_command_runs_elsewhere,
    _probe_resume_command_runs_elsewhere,
    _probe_preserved,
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
            root = pathlib.Path(tempfile.mkdtemp(prefix="wf-remedy-"))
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
        engine_mod.cli_command = _ORIG_CLI
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"workflow_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
