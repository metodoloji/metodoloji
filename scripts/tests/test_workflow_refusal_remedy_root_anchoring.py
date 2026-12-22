"""E-448: workflow refusals name runnable rooted remedies.

The bench `scripts/bench/bench_workflow_refusal_remedy_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

os.environ.setdefault("METODOLOJI_GATE_KEY",
                      "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from hooks.workflow import engine as engine_mod  # noqa: E402

WORKFLOW = PLUGIN / "hooks" / "scripts" / "workflow.py"
LEGACY = ("use --force to reset", "resume/force first", "`create`",
          "`create --force`", "`workflow.py resume`")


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


def _drive(root: pathlib.Path) -> None:
    engine_mod.create(str(root), _spec(), slug="demo")
    (root / "log.md").write_text("A1\n", encoding="utf-8")
    engine_mod.complete(str(root), "demo", "a")
    engine_mod.complete(str(root), "demo", "b", note="b")


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;`") for m in re.findall(
        r"(python3 \S+workflow\.py [^`\n]+?--project-root \S+)", text)]


def _assert_rooted(command: str, root: pathlib.Path, *needles: str) -> None:
    assert command.startswith("python3 " + str(WORKFLOW) + " "), command
    assert command.endswith(f"--project-root {root}"), command
    for needle in needles:
        assert needle in command, (needle, command)


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=env)


def test_create_existing_refusal_names_runnable_rooted_reset(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    project = tmp_path / "project"
    engine_mod.create(str(project), _spec(), slug="demo")
    first = engine_mod.create(str(project), _spec(), slug="demo")
    second = engine_mod.create(str(project), _spec(), slug="demo")
    error = first.get("error", "")
    assert first.get("ok") is False and "already exists" in error
    assert first["error"] == second["error"]
    commands = _commands(error)
    assert len(commands) == 1, error
    _assert_rooted(commands[0], project, " create ", " --slug demo ",
                   " --spec ", " --force")
    assert _run(commands[0], cwd).returncode == 0
    assert engine_mod.status(str(project), "demo").get("status") == "active"
    assert not list(cwd.iterdir())


def test_completed_run_refusals_name_runnable_rooted_reset(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    for action in ("complete", "resume"):
        project = tmp_path / action
        _drive(project)
        if action == "complete":
            result = engine_mod.complete(str(project), "demo", "b", note="again")
        else:
            result = engine_mod.resume(str(project), "demo")
        error = result.get("error", "")
        assert result.get("ok") is False and "completed" in error
        assert "resume/force first" not in error
        commands = _commands(error)
        assert len(commands) == 1, error
        _assert_rooted(commands[0], project, " create ", " --slug demo ",
                       " --spec ", " --force")
        assert _run(commands[0], cwd).returncode == 0
        state = engine_mod.status(str(project), "demo")
        assert state.get("status") == "active" and state.get("current") == "a"
        assert not list(cwd.iterdir())


def test_blocked_and_stale_foundation_refusals_name_runnable_rooted_remedies(tmp_path):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    blocked_project = tmp_path / "blocked"
    engine_mod.create(str(blocked_project), _spec(), slug="demo")
    engine_mod.block(str(blocked_project), "demo", "waiting")
    blocked = engine_mod.complete(str(blocked_project), "demo", "a")
    error = blocked.get("error", "")
    assert blocked.get("ok") is False and "blocked" in error
    assert "resume/force first" not in error
    commands = _commands(error)
    assert len(commands) == 1, error
    _assert_rooted(commands[0], blocked_project, " resume ", " --slug demo ")
    assert _run(commands[0], cwd).returncode == 0
    assert engine_mod.status(str(blocked_project), "demo").get("status") == "active"
    assert not list(cwd.iterdir())

    stale_project = tmp_path / "stale"
    engine_mod.create(str(stale_project), _spec(), slug="demo")
    artifact = stale_project / "log.md"
    artifact.write_text("A1\n", encoding="utf-8")
    engine_mod.complete(str(stale_project), "demo", "a")
    artifact.unlink()
    stale = engine_mod.complete(str(stale_project), "demo", "b", note="b")
    error2 = stale.get("error", "")
    assert stale.get("ok") is False and "no longer holds" in error2
    commands2 = _commands(error2)
    assert len(commands2) == 1, error2
    _assert_rooted(commands2[0], stale_project, " complete ", " --slug demo ",
                   " --stage b ", " --force")
    assert _run(commands2[0], cwd).returncode == 0
    assert engine_mod.status(str(stale_project), "demo").get("status") == "completed"
    assert not list(cwd.iterdir())


def test_refusals_carry_no_legacy_bare_wording_and_benign_ones_stay_command_free(tmp_path):
    project = tmp_path / "project"
    engine_mod.create(str(project), _spec(), slug="demo")
    fresh = engine_mod.create(str(project), _spec(), slug="demo")
    engine_mod.block(str(project), "demo", "waiting")
    blocked = engine_mod.complete(str(project), "demo", "a")
    done = tmp_path / "done"
    _drive(done)
    complete_err = engine_mod.complete(str(done), "demo", "b", note="x")
    resume_err = engine_mod.resume(str(done), "demo")
    texts = [fresh.get("error", ""), blocked.get("error", ""),
             complete_err.get("error", ""), resume_err.get("error", "")]
    for phrase in LEGACY:
        assert not any(phrase in text for text in texts), (phrase, texts)

    order = tmp_path / "order"
    engine_mod.create(str(order), _spec(), slug="demo")
    benign = [
        engine_mod.complete(str(order), "demo", "c", note="c").get("error", ""),
        engine_mod.complete(str(order), "demo", "unknown", force=True).get("error", ""),
        engine_mod.complete(str(order), "demo", "a").get("error", ""),
    ]
    assert "not the current stage" in benign[0]
    assert "unknown stage" in benign[1]
    assert "not satisfied" in benign[2]
    for text in benign:
        assert not _commands(text) and "workflow.py" not in text, text

    ghost = engine_mod.status(str(project), "ghost")
    assert ghost.get("error") == "no workflow 'ghost'."
