"""E-447: workflow advisories and refusals name runnable rooted commands.

The bench `scripts/bench/bench_workflow_remedy_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))
ENGINE = PLUGIN / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

os.environ.setdefault("METODOLOJI_GATE_KEY",
                      "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from hooks.workflow import advisory as advisory_mod  # noqa: E402
from hooks.workflow import engine as engine_mod  # noqa: E402

WORKFLOW = PLUGIN / "hooks" / "scripts" / "workflow.py"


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


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;`") for m in re.findall(
        r"(python3 \S+workflow\.py [^`\n]+?--project-root \S+)", text)]


def _assert_rooted(command: str, root: pathlib.Path, verb: str) -> None:
    assert command.startswith("python3 " + str(WORKFLOW) + " ")
    assert f" {verb} " in command
    assert command.endswith(f"--project-root {root}")


def test_active_and_blocked_advisories_are_rooted_and_runnable(tmp_path):
    engine_mod.create(str(tmp_path), _spec(), slug="demo")
    line = advisory_mod.peek(str(tmp_path))
    by_verb = {}
    for verb in ("status", "next", "complete"):
        found = [c for c in _commands(line) if f" {verb} --slug demo " in c]
        assert len(found) == 1, line
        _assert_rooted(found[0], tmp_path, verb)
        by_verb[verb] = found[0]
    assert "--stage <id>" in by_verb["complete"]
    assert "workflow.py status|next|complete" not in line
    assert "`workflow.py status" not in line

    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    run = _run(by_verb["status"], cwd)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout).get("slug") == "demo"
    assert not list(cwd.iterdir())

    engine_mod.block(str(tmp_path), "demo", "waiting on GSC access")
    blocked = advisory_mod.peek(str(tmp_path))
    resumes = [c for c in _commands(blocked) if " resume --slug demo " in c]
    assert len(resumes) == 1, blocked
    _assert_rooted(resumes[0], tmp_path, "resume")
    assert "`workflow.py resume`" not in blocked
    run2 = _run(resumes[0], cwd)
    assert run2.returncode == 0, run2.stderr
    assert engine_mod.status(str(tmp_path), "demo").get("status") == "active"
    assert not list(cwd.iterdir())


def test_multi_run_advisory_and_no_workflow_refusals(tmp_path):
    for slug in ("one", "two", "three"):
        engine_mod.create(str(tmp_path), _spec(), slug=slug)
    line = advisory_mod.peek(str(tmp_path))
    commands = _commands(line)
    assert len(commands) == 3, line
    status = [c for c in commands if " status --slug <slug> " in c]
    assert len(status) == 1, line
    _assert_rooted(status[0], tmp_path, "status")
    assert "(+1 more run)" in line
    assert all(c.endswith(f"--project-root {tmp_path}") for c in commands)

    refusal = engine_mod.status(str(tmp_path), "S-017")
    error = refusal.get("error", "")
    assert refusal.get("ok") is False
    assert "no workflow 'S-017'" in error
    adopt = [c for c in _commands(error) if " adopt --story S-017 " in c]
    listing = [c for c in _commands(error) if " list " in c]
    assert len(adopt) == 1 and len(listing) == 1, error
    _assert_rooted(adopt[0], tmp_path, "adopt")
    _assert_rooted(listing[0], tmp_path, "list")
    assert "`workflow.py adopt" not in error
    assert "`workflow.py list`" not in error

    other = engine_mod.status(str(tmp_path), "ghost")
    assert other.get("error") == "no workflow 'ghost'."
    assert not _commands(other.get("error", ""))


def test_session_start_workflow_offer_stays_rooted_and_advisory_read_only(tmp_path):
    stories = tmp_path / "docs/development/stories"
    stories.mkdir(parents=True)
    (stories / "S-1.md").write_text(
        "# Story: S-1 — demo\n\n- **Status:** in-progress\n", encoding="utf-8")
    (tmp_path / ".metodoloji").mkdir(exist_ok=True)
    old_env = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    os.environ.pop("OPENHANDS_PROJECT_DIR", None)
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
            ctx = audit_mod.session_start({"cwd": str(tmp_path)})["additionalContext"]
        finally:
            (bb_mod.pending_handoff_channels, bb_mod.compact_context,
             bb_mod.read_board, bb_mod.pending_alerts) = saved
    finally:
        if old_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old_env
    offers = [c for c in _commands(ctx) if " adopt --story S-1 " in c]
    assert len(offers) == 1, ctx
    _assert_rooted(offers[0], tmp_path, "adopt")

    engine_mod.create(str(tmp_path), _spec(), slug="demo")
    before = sorted((str(p.relative_to(tmp_path)), p.read_bytes())
                    for p in (tmp_path / ".metodoloji/workflow").rglob("*")
                    if p.is_file())
    line = advisory_mod.peek(str(tmp_path))
    after = sorted((str(p.relative_to(tmp_path)), p.read_bytes())
                   for p in (tmp_path / ".metodoloji/workflow").rglob("*")
                   if p.is_file())
    assert line and before == after
