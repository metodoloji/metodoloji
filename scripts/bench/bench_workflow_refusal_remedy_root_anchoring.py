#!/usr/bin/env python3
"""bench_workflow_refusal_remedy_root_anchoring — do workflow refusals name runnable rooted remedies?

    python3 scripts/bench/bench_workflow_refusal_remedy_root_anchoring.py --samples docs/experiments/E-448/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_refusal_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the create-existing refusal names a rooted reset command that resets the run from another cwd
  2. the complete-on-completed refusal names a rooted reset command that reopens the run from another cwd
  3. the resume-on-completed refusal names a rooted reset command that reopens the run from another cwd
  4. the complete-on-blocked refusal names a rooted resume command that lifts the block from another cwd
  5. the stale-foundation refusal names a rooted forced-complete command that accepts the stage from another cwd
  6. no refusal carries the legacy bare wording, and ordering/unknown-stage/evidence refusals stay command-free
  7. preserved invariant: the SessionStart workflow offer stays anchored and rooted, and non-story refusals stay hint-free
  8. every workflow command printed by the refusal surfaces is anchored and rooted, deterministic across calls, and leaves no files in the caller cwd

`--broken` replaces engine.cli_command with the pre-fix bare workflow.py
command spelling, restoring the non-runnable refusal prose.

The metric is `workflow_refusal_remedy_root_anchoring_accuracy`.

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

from hooks.workflow import engine as engine_mod  # noqa: E402

THRESHOLD = "workflow_refusal_remedy_root_anchoring_accuracy == 1.0"
WORKFLOW = str(ROOT / "hooks" / "scripts" / "workflow.py")
LEGACY = (
    "use --force to reset",
    "resume/force first",
    "`create`",
    "`create --force`",
    "`workflow.py resume`",
)

PROBE_NAMES = (
    "the create-existing refusal names a rooted reset command that resets the run from another cwd",
    "the complete-on-completed refusal names a rooted reset command that reopens the run from another cwd",
    "the resume-on-completed refusal names a rooted reset command that reopens the run from another cwd",
    "the complete-on-blocked refusal names a rooted resume command that lifts the block from another cwd",
    "the stale-foundation refusal names a rooted forced-complete command that accepts the stage from another cwd",
    "no refusal carries the legacy bare wording, and ordering/unknown-stage/evidence refusals stay command-free",
    "preserved invariant: the SessionStart workflow offer stays anchored and rooted, and non-story refusals stay hint-free",
    "every workflow command printed by the refusal surfaces is anchored and rooted, deterministic across calls, and leaves no files in the caller cwd",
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


def _drive_to_completion(root) -> None:
    engine_mod.create(str(root), _spec(), slug="demo")
    (pathlib.Path(root) / "log.md").write_text("A1\n", encoding="utf-8")
    engine_mod.complete(str(root), "demo", "a")
    engine_mod.complete(str(root), "demo", "b", note="b")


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


def _anchored(command: str, root, *needles: str) -> bool:
    return (bool(command)
            and command.startswith("python3 " + WORKFLOW + " ")
            and command.endswith(f"--project-root {root}")
            and all(needle in command for needle in needles))


def _first(error: str) -> str:
    return _commands(error)[0] if _commands(error) else ""


def _probe_create_existing(root):
    engine_mod.create(str(root), _spec(), slug="demo")
    result = engine_mod.create(str(root), _spec(), slug="demo")
    error = result.get("error", "")
    command = _first(error)
    cwd = _cwd_of(root)
    proc = _run(command, cwd) if _anchored(command, root, " create ", " --slug demo ", " --force") else {"rc": -1}
    ok = (result.get("ok") is False
          and "already exists" in error
          and _anchored(command, root, " create ", " --slug demo ", " --force")
          and " --spec " in command
          and proc["rc"] == 0
          and engine_mod.status(str(root), "demo").get("status") == "active"
          and not list(cwd.iterdir()))
    return ok, f"error={error!r} command={command!r} rc={proc['rc']} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_complete_completed(root):
    _drive_to_completion(root)
    result = engine_mod.complete(str(root), "demo", "b", note="again")
    error = result.get("error", "")
    command = _first(error)
    cwd = _cwd_of(root)
    proc = _run(command, cwd) if _anchored(command, root, " create ", " --slug demo ", " --force") else {"rc": -1}
    state = engine_mod.status(str(root), "demo")
    ok = (result.get("ok") is False
          and "completed" in error
          and _anchored(command, root, " create ", " --slug demo ", " --force")
          and " --spec " in command
          and proc["rc"] == 0 and state.get("status") == "active"
          and state.get("current") == "a"
          and not list(cwd.iterdir()))
    return ok, f"error={error!r} command={command!r} rc={proc['rc']} state={state} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_resume_completed(root):
    _drive_to_completion(root)
    result = engine_mod.resume(str(root), "demo")
    error = result.get("error", "")
    command = _first(error)
    cwd = _cwd_of(root)
    proc = _run(command, cwd) if _anchored(command, root, " create ", " --slug demo ", " --force") else {"rc": -1}
    state = engine_mod.status(str(root), "demo")
    ok = (result.get("ok") is False
          and "completed" in error
          and _anchored(command, root, " create ", " --slug demo ", " --force")
          and " --spec " in command
          and proc["rc"] == 0 and state.get("status") == "active"
          and state.get("current") == "a"
          and not list(cwd.iterdir()))
    return ok, f"error={error!r} command={command!r} rc={proc['rc']} state={state} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_complete_blocked(root):
    engine_mod.create(str(root), _spec(), slug="demo")
    engine_mod.block(str(root), "demo", "waiting")
    result = engine_mod.complete(str(root), "demo", "a")
    error = result.get("error", "")
    command = _first(error)
    cwd = _cwd_of(root)
    proc = _run(command, cwd) if _anchored(command, root, " resume ", " --slug demo ") else {"rc": -1}
    state = engine_mod.status(str(root), "demo")
    ok = (result.get("ok") is False
          and "blocked" in error
          and _anchored(command, root, " resume ", " --slug demo ")
          and proc["rc"] == 0 and state.get("status") == "active"
          and not list(cwd.iterdir()))
    return ok, f"error={error!r} command={command!r} rc={proc['rc']} state={state} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_stale_foundation(root):
    engine_mod.create(str(root), _spec(), slug="demo")
    artifact = pathlib.Path(root) / "log.md"
    artifact.write_text("A1\n", encoding="utf-8")
    engine_mod.complete(str(root), "demo", "a")
    artifact.unlink()
    result = engine_mod.complete(str(root), "demo", "b", note="b")
    error = result.get("error", "")
    command = _first(error)
    cwd = _cwd_of(root)
    proc = _run(command, cwd) if _anchored(
        command, root, " complete ", " --slug demo ", " --stage b ", " --force") else {"rc": -1}
    state = engine_mod.status(str(root), "demo")
    ok = (result.get("ok") is False
          and "no longer holds" in error
          and _anchored(command, root, " complete ", " --slug demo ", " --stage b ", " --force")
          and proc["rc"] == 0 and state.get("status") == "completed"
          and not list(cwd.iterdir()))
    return ok, f"error={error!r} command={command!r} rc={proc['rc']} state={state} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_legacy_and_benign(root):
    engine_mod.create(str(root), _spec(), slug="demo")
    fresh = engine_mod.create(str(root), _spec(), slug="demo")
    engine_mod.block(str(root), "demo", "waiting")
    blocked = engine_mod.complete(str(root), "demo", "a")
    stale_root = pathlib.Path(root) / "stale"
    engine_mod.create(str(stale_root), _spec(), slug="demo")
    (stale_root / "log.md").write_text("A1\n", encoding="utf-8")
    engine_mod.complete(str(stale_root), "demo", "a")
    (stale_root / "log.md").unlink()
    stale = engine_mod.complete(str(stale_root), "demo", "b", note="b")
    _drive_to_completion(pathlib.Path(root) / "done")
    complete_err = engine_mod.complete(str(pathlib.Path(root) / "done"), "demo", "b", note="x")
    resume_err = engine_mod.resume(str(pathlib.Path(root) / "done"), "demo")
    texts = [fresh.get("error", ""), blocked.get("error", ""),
             stale.get("error", ""), complete_err.get("error", ""),
             resume_err.get("error", "")]
    legacy = [phrase for phrase in LEGACY if any(phrase in t for t in texts)]

    order_root = pathlib.Path(root) / "order"
    engine_mod.create(str(order_root), _spec(), slug="demo")
    out_of_order = engine_mod.complete(str(order_root), "demo", "c", note="c")
    unknown = engine_mod.complete(str(order_root), "demo", "unknown", force=True)
    unsatisfied = engine_mod.complete(str(order_root), "demo", "a")
    benign = [out_of_order.get("error", ""), unknown.get("error", ""),
              unsatisfied.get("error", "")]
    ok = (not legacy
          and "not the current stage" in benign[0]
          and "unknown stage" in benign[1]
          and "not satisfied" in benign[2]
          and all(not _commands(t) and "workflow.py" not in t for t in benign))
    return ok, f"legacy={legacy} benign={benign}"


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
        saved = (bb_mod.pending_handoff_channels, bb_mod.compact_context,
                 bb_mod.read_board, bb_mod.pending_alerts)
        bb_mod.pending_handoff_channels = lambda _root: {}
        bb_mod.compact_context = lambda _root: {"methodology": {}}
        bb_mod.read_board = lambda _root: {}
        bb_mod.pending_alerts = lambda _root, _channel: []
        try:
            ctx = audit_mod.session_start({"cwd": str(root)})["additionalContext"]
        finally:
            (bb_mod.pending_handoff_channels, bb_mod.compact_context,
             bb_mod.read_board, bb_mod.pending_alerts) = saved
    finally:
        if old_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old_env
        if inserted and engine_path in sys.path:
            sys.path.remove(engine_path)
    offers = [c for c in _commands(ctx) if " adopt --story S-1 " in c]
    offer = offers[0] if len(offers) == 1 else ""
    ghost = engine_mod.status(str(root), "ghost")
    ok = (_anchored(offer, root, " adopt ", " --story S-1 ")
          and ghost.get("ok") is False
          and ghost.get("error") == "no workflow 'ghost'.")
    return ok, f"offer={offer!r} ghost={ghost!r}"


def _probe_all_commands_rooted(root):
    engine_mod.create(str(root), _spec(), slug="demo")
    create_err = engine_mod.create(str(root), _spec(), slug="demo").get("error", "")
    create_err2 = engine_mod.create(str(root), _spec(), slug="demo").get("error", "")
    engine_mod.block(str(root), "demo", "waiting")
    blocked_err = engine_mod.complete(str(root), "demo", "a").get("error", "")
    engine_mod.resume(str(root), "demo")
    (pathlib.Path(root) / "log.md").write_text("A1\n", encoding="utf-8")
    engine_mod.complete(str(root), "demo", "a")
    (pathlib.Path(root) / "log.md").unlink()
    stale_err = engine_mod.complete(str(root), "demo", "b", note="b").get("error", "")
    done_root = pathlib.Path(root) / "done"
    _drive_to_completion(done_root)
    complete_err = engine_mod.complete(str(done_root), "demo", "b", note="x").get("error", "")
    resume_err = engine_mod.resume(str(done_root), "demo").get("error", "")
    texts = [create_err, blocked_err, stale_err, complete_err, resume_err]
    commands = [c for t in texts for c in _commands(t)]
    cwd = _cwd_of(root)
    ok = (len(commands) == 5
          and all(_anchored(c, root) or _anchored(c, done_root)
                  for c in commands)
          and create_err == create_err2
          and not list(cwd.iterdir()))
    return ok, f"commands={commands!r} deterministic={create_err == create_err2} cwd={sorted(p.name for p in cwd.iterdir())}"


PROBES = (
    _probe_create_existing,
    _probe_complete_completed,
    _probe_resume_completed,
    _probe_complete_blocked,
    _probe_stale_foundation,
    _probe_legacy_and_benign,
    _probe_preserved,
    _probe_all_commands_rooted,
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
            root = pathlib.Path(tempfile.mkdtemp(prefix="wf-refusal-"))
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
    print(f"workflow_refusal_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
