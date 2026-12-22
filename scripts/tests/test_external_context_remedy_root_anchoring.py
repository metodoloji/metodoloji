"""E-458: external-context's printed remedies name runnable rooted commands.

The bench `scripts/bench/bench_external_context_remedy_root_anchoring.py` is
the measured contract; these tests pin the same rule on the live CLI.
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
SCRIPT = PLUGIN / "scripts" / "external-context.py"
TEMPLATE = PLUGIN / "templates" / "external-context.md"
README_TEMPLATE = PLUGIN / "templates" / "external-context-README.md"
URL = "https://github.com/mastra-ai/mastra"


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _project(root: pathlib.Path) -> pathlib.Path:
    project = root / "my project"
    registry = project / "docs" / "research" / "external"
    registry.mkdir(parents=True)
    (registry / "_template.md").write_text(
        TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    (registry / "README.md").write_text(
        README_TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    return project


def _complete(root: pathlib.Path) -> pathlib.Path:
    import importlib.util
    spec = importlib.util.spec_from_file_location("external_context", SCRIPT)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    entry = root / "docs" / "research" / "external" / "mastra" / "context.md"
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
    filler = ("Observed evidence recorded during the analysis pass; "
              "see docs/research/external for the registry.")
    text = re.sub(r"<[^<>\n]+>", filler, text)
    entry.write_text(text, encoding="utf-8")
    return entry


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
        r"`(python3 [^`\n]*external-context\.py [^`\n]+?)`", text)]


def _first(text: str) -> str:
    commands = _commands(text)
    return commands[0] if len(commands) == 1 else ""


def test_prepare_and_finalize_remedies_run_rooted_from_elsewhere(tmp_path):
    project = _project(tmp_path)
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    prepared = _cli(["prepare", "--project-root", str(project),
                     "--source", URL, "--name", "Mastra"], cwd)
    assert prepared.returncode == 0, prepared.stderr
    command = _first(prepared.stdout)
    assert command.startswith("python3 " + shlex.quote(str(SCRIPT)) + " finalize ")
    assert "--slug mastra" in command
    assert command.endswith(
        "--project-root " + shlex.quote(str(project.resolve())))
    for phrase in ("then run finalize", "re-run finalize"):
        assert phrase not in prepared.stdout

    incomplete = _cli(["finalize", "--project-root", str(project),
                       "--slug", "mastra"], cwd)
    assert incomplete.returncode == 1 and "Not registered" in incomplete.stdout
    failure_command = _first(incomplete.stdout)
    assert failure_command.startswith("python3 " + shlex.quote(str(SCRIPT)) + " finalize ")
    assert failure_command.endswith(
        "--project-root " + shlex.quote(str(project.resolve())))

    _complete(project)
    run = _run(command, cwd)
    assert run.returncode == 0, run.stderr
    assert "Registered" in run.stdout
    assert "(mastra/context.md)" in (
        project / "docs" / "research" / "external" / "README.md").read_text(
            encoding="utf-8")

    refreshed = _cli(["refresh", "--project-root", str(project),
                      "--slug", "mastra"], cwd)
    assert refreshed.returncode == 0 and "Next:" in refreshed.stdout
    refresh_command = _first(refreshed.stdout)
    assert refresh_command.endswith(
        "--project-root " + shlex.quote(str(project.resolve())))
    assert not list(cwd.iterdir())


def test_check_and_discard_remedies_run_and_json_stays_valid(tmp_path):
    project = _project(tmp_path)
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    prepared = _cli(["prepare", "--project-root", str(project),
                     "--source", URL, "--name", "Mastra", "--json"], cwd)
    payload = json.loads(prepared.stdout)
    assert _first(payload["next"]).startswith(
        "python3 " + shlex.quote(str(SCRIPT)) + " finalize ")
    _complete(project)
    finalized = _cli(["finalize", "--project-root", str(project),
                      "--slug", "mastra"], cwd)
    assert finalized.returncode == 0, finalized.stderr

    readme = project / "docs" / "research" / "external" / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace(
        "[Mastra](mastra/context.md)", "[Broken](mastra/context.md)"),
        encoding="utf-8")
    checked = _cli(["check", "--project-root", str(project)], cwd)
    assert checked.returncode == 1
    rebuild = _first(checked.stdout)
    assert rebuild.startswith("python3 " + shlex.quote(str(SCRIPT)) + " rebuild-index ")
    assert rebuild.endswith("--project-root " + shlex.quote(str(project.resolve())))
    assert _run(rebuild, cwd).returncode == 0
    assert _cli(["check", "--project-root", str(project)], cwd).returncode == 0

    refused = _cli(["discard", "--project-root", str(project),
                    "--slug", "mastra"], cwd)
    assert refused.returncode == 2
    assert "pass --force to archive it" not in refused.stderr
    discard = _first(refused.stderr)
    assert discard.startswith("python3 " + shlex.quote(str(SCRIPT)) + " discard ")
    assert "--force" in discard
    assert discard.endswith("--project-root " + shlex.quote(str(project.resolve())))
    archived = _run(discard, cwd)
    assert archived.returncode == 0 and "Archived" in archived.stdout
    assert not list(cwd.iterdir())
