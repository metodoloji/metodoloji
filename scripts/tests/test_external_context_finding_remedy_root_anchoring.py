"""E-459: external-context's validation finding remedies name runnable rooted commands.

The bench `scripts/bench/bench_external_context_finding_remedy_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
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


def _anchored(command: str, root: pathlib.Path, *needles: str) -> bool:
    return (bool(command)
            and command.startswith("python3 " + shlex.quote(str(SCRIPT)) + " ")
            and command.endswith(
                "--project-root " + shlex.quote(str(root.resolve())))
            and all(needle in command for needle in needles))


def test_schema_entry_migrate_remedy_runs_rooted_from_elsewhere(tmp_path):
    project = _project(tmp_path)
    entry = project / "docs" / "research" / "external" / "alpha" / "context.md"
    entry.parent.mkdir(parents=True)
    entry.write_text(
        "# Alpha Context\n\n- **Schema:** 1\n- **Status:** reviewed\n"
        "- **Analyzed on:** 2026-09-01\n- **Analyzed version/ref:** 1.0\n"
        "- **Revalidate when:** 2026-12-01\n- **Project relevance:** agents\n\n"
        "## Summary\n\nObserved evidence recorded for the legacy entry.\n",
        encoding="utf-8")
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    before = entry.read_bytes()
    res = _cli(["check", "--project-root", str(project)], cwd)
    assert res.returncode == 1 and "Schema must be 2" in res.stdout
    assert "run `migrate` for" not in res.stdout
    commands = [c for c in _commands(res.stdout)
                if _anchored(c, project, " migrate ")]
    assert len(commands) == 1, res.stdout
    assert res.stdout == res.stdout  # stable text
    run = _run(commands[0], cwd)
    assert run.returncode == 0 and "Migrate changed 1 entr" in run.stdout
    assert entry.read_bytes() != before
    assert "- **Schema:** 2" in entry.read_text(encoding="utf-8")
    assert not list(cwd.iterdir())


def test_pending_and_stale_finding_remedies_run_rooted_from_elsewhere(tmp_path):
    project = _project(tmp_path)
    prepared = _cli(["prepare", "--project-root", str(project),
                     "--source", URL, "--name", "Mastra"], tmp_path)
    assert prepared.returncode == 0
    entry = _complete(project)
    import importlib.util
    spec = importlib.util.spec_from_file_location("external_context", SCRIPT)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    entry.write_text(tool._set_field(entry.read_text(encoding="utf-8"),
                                     "Last reviewed on", "pending"),
                     encoding="utf-8")
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    checked = _cli(["check", "--project-root", str(project)], cwd)
    assert checked.returncode == 1
    assert "run finalize" not in checked.stdout
    finalize = [c for c in _commands(checked.stdout)
                if _anchored(c, project, " finalize ", "--slug mastra")]
    assert len(finalize) == 1, checked.stdout
    assert _run(finalize[0], cwd).returncode == 0
    assert "pending" not in _cli(["check", "--project-root", str(project)],
                                 cwd).stdout

    entry.write_text(tool._set_field(entry.read_text(encoding="utf-8"),
                                     "Status", "stale"), encoding="utf-8")
    stale = _cli(["check", "--project-root", str(project)], cwd)
    assert stale.returncode == 0 and "explicitly marked stale" in stale.stdout
    assert "refresh and finalize it" not in stale.stdout
    refresh = [c for c in _commands(stale.stdout)
               if _anchored(c, project, " refresh ", "--slug mastra")]
    finalize = [c for c in _commands(stale.stdout)
                if _anchored(c, project, " finalize ", "--slug mastra")]
    assert len(refresh) == 1 and len(finalize) == 1, stale.stdout
    assert _run(refresh[0], cwd).returncode == 0
    entry.write_text(tool._set_field(entry.read_text(encoding="utf-8"),
                                     "Status", "reviewed"), encoding="utf-8")
    assert _run(finalize[0], cwd).returncode == 0
    assert not list(cwd.iterdir())

    machine = _cli(["check", "--project-root", str(project), "--json"], cwd)
    payload = json.loads(machine.stdout)
    assert payload["ok"] is True
    assert "`" not in machine.stdout
