"""E-462: external-context's missing-skeleton remedies name runnable rooted commands.

The bench `scripts/bench/bench_external_context_missing_init_remedy_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = PLUGIN / "scripts" / "external-context.py"
SKELETON = PLUGIN / "hooks" / "scripts" / "skeleton.py"
TEMPLATE = PLUGIN / "templates" / "external-context.md"
README_TEMPLATE = PLUGIN / "templates" / "external-context-README.md"
URL = "https://github.com/mastra-ai/mastra"


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _cli(args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]+\.py [^`\n]+?)`", text)]


def _install_anchored(command: str, root: pathlib.Path) -> bool:
    return (command.startswith("python3 " + shlex.quote(str(SKELETON)) + " ")
            and command.endswith(
                "--project-root " + shlex.quote(str(root.resolve())))
            and " --install " in command)


def _self_anchored(command: str, root: pathlib.Path, *needles: str) -> bool:
    return (command.startswith("python3 " + shlex.quote(str(SCRIPT)) + " ")
            and command.endswith(
                "--project-root " + shlex.quote(str(root.resolve())))
            and all(needle in command for needle in needles))


def _tool():
    spec = importlib.util.spec_from_file_location("external_context", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_check_missing_registry_names_rooted_init_and_install_runs(tmp_path):
    project = tmp_path / "my workspace" / "project"
    project.mkdir(parents=True)
    cwd = tmp_path / "other place"
    cwd.mkdir()
    res = _cli(["check", "--project-root", "my workspace/project"], tmp_path)
    assert res.returncode == 1
    assert "registry is missing" in res.stdout
    assert "/metodoloji:init" not in res.stdout + res.stderr
    commands = [c for c in _commands(res.stdout + res.stderr)
                if _install_anchored(c, project)]
    assert len(commands) == 1, res.stdout
    assert " --project-root my workspace/project " not in res.stdout

    machine = _cli(["check", "--project-root", str(project), "--json"], cwd)
    payload = json.loads(machine.stdout)
    json_commands = [c for finding in payload["index_findings"]
                     for c in _commands(finding)
                     if _install_anchored(c, project)]
    assert json_commands == commands

    assert _run(commands[0], cwd).returncode == 0
    registry = project / "docs" / "research" / "external"
    assert (registry / "_template.md").is_file()
    assert (registry / "README.md").is_file()
    clean = _cli(["check", "--project-root", str(project)], cwd)
    assert clean.returncode == 0 and not _commands(clean.stdout + clean.stderr)
    missing = _cli(["refresh", "--project-root", str(project),
                    "--slug", "ghost"], cwd)
    assert missing.returncode == 2
    assert not _commands(missing.stdout + missing.stderr)
    assert not list(cwd.iterdir())


def test_check_missing_and_drifted_index_names_rooted_rebuild_index(tmp_path):
    project = tmp_path / "project"
    registry = project / "docs" / "research" / "external"
    registry.mkdir(parents=True)
    (registry / "_template.md").write_text(
        TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    missing = _cli(["check", "--project-root", str(project)], cwd)
    assert missing.returncode == 1
    assert "registry README is missing" in missing.stdout
    commands = [c for c in _commands(missing.stdout)
                if _self_anchored(c, project, " rebuild-index ")]
    assert len(commands) == 1, missing.stdout
    assert _run(commands[0], cwd).returncode == 0
    assert (registry / "README.md").is_file()

    tool = _tool()
    tool.prepare(project, URL, name="Mastra", slug="mastra")
    entry = registry / "mastra" / "context.md"
    text = entry.read_text(encoding="utf-8")
    values = {
        "Status": "reviewed",
        "Analyzed version/ref": "v0.31.0",
        "Revalidate when": "a new minor release is published",
        "Revalidate after": "2099-01-01",
        "Last reviewed on": "2026-10-30",
        "Reviewer": "test-reviewer",
        "Project relevance": "AI agent runtime for the research workflow",
        "Aliases": "mastra-ai",
    }
    for label, value in values.items():
        text = tool._set_field(text, label, value)
    for label in tool.INTEGRATION_BULLETS:
        text = tool._set_field(text, label, "observed in the upstream documentation")
    text = tool._set_field(text, "Known gaps", "none observed")
    text = text.replace("| <ref>; ", "| v0.31.0; ").replace(
        "| <what was inspected> |", "| README, docs and examples |")
    text = text.replace(
        "| YYYY-MM-DD | <ref> | initial analysis | <reviewer> |",
        "| 2026-10-30 | v0.31.0 | initial analysis | test-reviewer |")
    text = re.sub(r"<[^<>\n]+>", "Observed evidence recorded during the pass.",
                  text)
    entry.write_text(text, encoding="utf-8")
    assert _cli(["finalize", "--project-root", str(project),
                 "--slug", "mastra"], cwd).returncode == 0

    readme = registry / "README.md"
    readme.write_text(re.sub(r"- \[Mastra\].*\n", "",
                             readme.read_text(encoding="utf-8")),
                      encoding="utf-8")
    drifted = _cli(["check", "--project-root", str(project)], cwd)
    assert drifted.returncode == 1
    assert "entries missing from the index" in drifted.stdout
    repair = [c for c in _commands(drifted.stdout)
              if _self_anchored(c, project, " rebuild-index ")]
    assert repair, drifted.stdout
    assert _run(repair[0], cwd).returncode == 0
    assert _cli(["check", "--project-root", str(project)], cwd).returncode == 0
    assert not list(cwd.iterdir())


def test_template_missing_remedy_runs_and_legacy_wording_is_gone(tmp_path):
    tool = _tool()
    tool.PLUGIN_TEMPLATE_REL = "templates/__missing_external_context_template__.md"
    project = tmp_path / "project"
    project.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()

    def call(argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        old = os.getcwd()
        os.chdir(str(cwd))
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = tool.main(argv)
        finally:
            os.chdir(old)
        return rc, out.getvalue(), err.getvalue()

    rc, out, err = call(["prepare", "--project-root", str(project),
                         "--source", URL, "--name", "Mastra"])
    assert rc == 2
    assert "no external-context template found" in err
    assert "/metodoloji:init" not in out + err
    commands = [c for c in _commands(err) if _install_anchored(c, project)]
    assert len(commands) == 1, err
    machine = call(["prepare", "--project-root", str(project),
                    "--source", URL, "--name", "Mastra", "--json"])
    payload = json.loads(machine[1])
    assert machine[0] == 2
    json_commands = [c for c in _commands(payload["error"])
                     if _install_anchored(c, project)]
    assert json_commands == commands
    assert call(["prepare", "--project-root", str(project),
                 "--source", URL, "--name", "Mastra"]) == (rc, out, err)
    assert _run(commands[0], cwd).returncode == 0
    assert tool.prepare(project, URL, name="Mastra")["ok"] is True
    assert not list(cwd.iterdir())
