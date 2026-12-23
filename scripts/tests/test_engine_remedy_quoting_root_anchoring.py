"""E-470: engine remedy helpers shell-quote spaced and apostrophe paths.

The bench `scripts/bench/bench_engine_remedy_quoting_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live engine surfaces.
"""

from __future__ import annotations

import json
import os
import pathlib
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import config  # noqa: E402
from modules import guard  # noqa: E402
from modules import quality_gate  # noqa: E402
from modules import utils  # noqa: E402

BLACKBOARD = PLUGIN / "hooks/scripts/blackboard.py"
RUN_EXP = PLUGIN / "skills/research-experiment/scripts/run_experiment.py"

PLAN_RECORD = """## Experiment: E-010 — plan
- **Status:** planned
- **Theory:** t
- **Hypothesis:** H-010: "x"
- **Measurement Metrics:** x
- **Experiment Design:** d
- **Code Scope:** none

## Implementation Plan (GRP)

- **Planned Files:** src/a.py
- **Amendments:** none
"""


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _run(command: str, cwd: pathlib.Path, env: dict | None = None):
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=env or _env())


def test_shared_helpers_quote_paths_and_keep_placeholders_readable(tmp_path):
    fake_plugin = tmp_path / "it's my plugin"
    project = tmp_path / "it's my project"
    project.mkdir()
    original = config._METHODOLOGY_ROOT
    config._METHODOLOGY_ROOT = fake_plugin
    try:
        plain = utils.plugin_script_cmd("scripts/x.py", "--run", "<cmd>",
                                        "--channel", "handoff.<skill>")
        rooted = utils.plugin_project_cmd(
            "scripts/create-qr-record.py", str(project),
            "--story", str(project / "story file.md"))
    finally:
        config._METHODOLOGY_ROOT = original
    assert shlex.split(plain) == [
        "python3", str(fake_plugin / "scripts/x.py"),
        "--run", "<cmd>", "--channel", "handoff.<skill>"]
    assert "--run <cmd>" in plain
    assert "--channel handoff.<skill>" in plain
    assert shlex.split(rooted) == [
        "python3", str(fake_plugin / "scripts/create-qr-record.py"),
        "--story", str(project / "story file.md"),
        "--project-root", str(project)]
    assert f"--project-root {project}" not in rooted


def test_board_amend_and_ir_commands_run_from_another_spaced_cwd(tmp_path):
    project = tmp_path / "board it's project"
    project.mkdir()
    cwd = tmp_path / "caller place"
    cwd.mkdir()
    run_cwd = tmp_path / "run place"
    run_cwd.mkdir()
    board = utils.plugin_board_cmd(
        str(project), "write", "--key", "k", "--value", "v", "--type", "state")
    proc = _run(board, run_cwd)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["root"] == str(project)
    assert (project / ".metodoloji").is_dir()

    amend_project = tmp_path / "amend it's project"
    rec = amend_project / "docs/experiments/E-010.md"
    rec.parent.mkdir(parents=True)
    rec.write_text(PLAN_RECORD, encoding="utf-8")
    (amend_project / "src").mkdir()
    (amend_project / "src/b.py").write_text("y = 2\n", encoding="utf-8")
    command = utils.amend_plan_command(str(amend_project), "src/b.py")
    tokens = shlex.split(command)
    assert tokens[tokens.index("--amend-plan") + 1] == str(rec)
    assert tokens[tokens.index("--files") + 1] == "src/b.py"
    assert tokens[tokens.index("--reason") + 1] == "<why>"
    assert tokens[tokens.index("--project-root") + 1] == str(amend_project)
    amended = _run(command.replace("<why>", "needed because spaced"), run_cwd)
    assert amended.returncode == 0, amended.stdout + amended.stderr
    assert "src/b.py" in rec.read_text(encoding="utf-8")

    draft_project = tmp_path / "draft it's project"
    draft_project.mkdir()
    install = subprocess.run(
        [sys.executable, str(PLUGIN / "hooks/scripts/skeleton.py"),
         "--install", "--project-root", str(draft_project)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(tmp_path), env=_env())
    assert install.returncode == 0, install.stderr
    draft = utils.ir_draft_cmd(str(draft_project), ["S-001"])
    created = _run(draft, run_cwd)
    assert created.returncode == 0, created.stdout + created.stderr
    assert len(list((draft_project / "docs/development").glob("IR-*.md"))) == 1
    assert not list(cwd.iterdir()) and not list(run_cwd.iterdir())


def test_guard_denial_and_qr_remedy_quote_spaced_project(tmp_path):
    project = tmp_path / "guard it's project"
    project.mkdir()
    old_env = dict(os.environ)
    old_gate = config._hook_gate_value
    try:
        os.environ["CLAUDE_PROJECT_DIR"] = str(project)
        os.environ.pop("OPENHANDS_PROJECT_DIR", None)
        config._hook_gate_value = lambda key: "hard"
        res = guard.guard({"tool_name": "file_editor",
                           "tool_input": {"path": "src/app.py",
                                          "content": "x = 1"}})
    finally:
        os.environ.clear()
        os.environ.update(old_env)
        config._hook_gate_value = old_gate
    assert res["decision"] == "deny"
    reason = res["reason"]
    record = str(project / "docs/experiments/E-XXX.md")
    run_cmd = reason.split("get approval with ", 1)[1].split(
        " Plan path (E-065):", 1)[0].strip()
    amend_cmd = reason.split("without re-measuring: ", 1)[1].split(
        ". A decided record", 1)[0].strip()
    run_tokens = shlex.split(run_cmd)
    amend_tokens = shlex.split(amend_cmd)
    assert run_tokens[:2] == ["python3", str(RUN_EXP)]
    assert run_tokens[run_tokens.index("--record") + 1] == record
    assert run_tokens[run_tokens.index("--run") + 1] == "<cmd>"
    assert run_tokens[run_tokens.index("--project-root") + 1] == str(project)
    assert amend_tokens[:2] == run_tokens[:2]
    assert amend_tokens[amend_tokens.index("--amend-plan") + 1] == record
    assert amend_tokens[amend_tokens.index("--files") + 1] == "src/app.py"
    assert amend_tokens[amend_tokens.index("--reason") + 1] == "<why>"
    assert amend_tokens[amend_tokens.index("--project-root") + 1] == str(project)
    assert f"--project-root {project}" not in reason
    assert f"--record {record}" not in reason

    remedy = guard._qr_remedy(str(project), ["S-001"])
    story = str(project / "docs/development/stories/S-001.md")
    assert shlex.split(remedy) == [
        "python3", str(PLUGIN / "scripts/create-qr-record.py"),
        "--story", story, "--project-root", str(project)]
    assert f"--story {story}" not in remedy


def test_deferred_migrate_and_scoped_plugin_commands_are_quoted(tmp_path):
    project = tmp_path / "migrate it's project"
    project.mkdir()
    migrate = quality_gate._deferred_migrate_cmd(str(project))
    assert shlex.split(migrate) == [
        "python3", str(PLUGIN / "skills/code-review/scripts/deferred-work.py"),
        "--migrate", "--write", "--project-root", str(project)]
    assert f"--project-root {project}" not in migrate
    scoped = guard._plugin_script_cmd(
        "hooks/scripts/workflow.py", "adopt", "--story", "S-001")
    assert shlex.split(scoped) == [
        "python3", str(PLUGIN / "hooks/scripts/workflow.py"),
        "adopt", "--story", "S-001"]
    first = utils.plugin_board_cmd(str(project), "read")
    assert first == utils.plugin_board_cmd(str(project), "read")
