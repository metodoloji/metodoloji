"""E-460: external-context's collision and refresh refusals name runnable rooted commands.

The bench `scripts/bench/bench_external_context_refusal_remedy_root_anchoring.py`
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
    project = root / "project"
    registry = project / "docs" / "research" / "external"
    registry.mkdir(parents=True)
    (registry / "_template.md").write_text(
        TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    (registry / "README.md").write_text(
        README_TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    return project


def _tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location("external_context", SCRIPT)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


def _complete(project: pathlib.Path, name: str = "Mastra",
              slug: str = "mastra") -> pathlib.Path:
    tool = _tool()
    entry = (project / "docs" / "research" / "external" / slug / "context.md")
    if not entry.exists():
        tool.prepare(project, URL if name == "Mastra" else
                     f"https://{slug}.example/docs", name=name, slug=slug)
    text = entry.read_text(encoding="utf-8")
    values = {
        "Status": "reviewed",
        "Analyzed version/ref": "v0.31.0",
        "Revalidate when": "a new minor release is published",
        "Revalidate after": "2099-01-01",
        "Last reviewed on": "2026-10-30",
        "Reviewer": "test-reviewer",
        "Project relevance": "AI agent runtime for the research workflow",
        "Aliases": f"{name.lower()}-alias",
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


def test_collision_refusals_name_runnable_prepare_and_refresh(tmp_path):
    project = _project(tmp_path)
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    tool = _tool()
    tool.prepare(project, URL, name="Mastra", slug="mastra-core")
    _complete(project, name="Mastra", slug="mastra-core")
    assert tool.finalize(project, "mastra-core")["ok"] is True

    name = _cli(["prepare", "--project-root", str(project),
                 "--source", "https://mastra.ai/docs", "--name", "Mastra"], cwd)
    assert name.returncode == 2
    assert "already registered" in name.stderr
    assert "choose --slug" not in name.stderr
    refresh = [c for c in _commands(name.stderr)
               if _anchored(c, project, " refresh ", "--slug mastra-core")]
    assert len(refresh) == 1, name.stderr
    assert "update that entry instead of creating a duplicate" not in name.stderr
    assert _run(refresh[0], cwd).returncode == 0
    entry = project / "docs" / "research" / "external" / "mastra-core" / "context.md"
    assert "- **Status:** revalidating" in entry.read_text(encoding="utf-8")

    second = _cli(["prepare", "--project-root", str(project),
                   "--source", "https://mastra.ai/docs", "--name", "Docs",
                   "--slug", "mastra-core"], cwd)
    assert second.returncode == 2
    prepare = [c for c in _commands(second.stderr)
               if _anchored(c, project, " prepare ", "--slug mastra-core-2")]
    assert len(prepare) == 1, second.stderr
    assert "choose --slug" not in second.stderr
    assert _run(prepare[0], cwd).returncode == 0
    created = project / "docs" / "research" / "external" / "mastra-core-2" / "context.md"
    assert created.is_file()

    source = _cli(["prepare", "--project-root", str(project),
                   "--source", "https://GitHub.com/mastra-ai/mastra.git",
                   "--name", "Other"], cwd)
    assert source.returncode == 2
    assert "update it with refresh instead of creating a second entry" not in source.stderr
    assert any(_anchored(c, project, " refresh ", "--slug mastra-core")
               for c in _commands(source.stderr))

    alias = _cli(["prepare", "--project-root", str(project),
                  "--source", "https://beta.example/docs", "--name", "Beta",
                  "--slug", "mastra-alias"], cwd)
    assert alias.returncode == 2
    assert "choose a slug outside" not in alias.stderr
    alias_cmd = [c for c in _commands(alias.stderr)
                 if _anchored(c, project, " prepare ", "--slug mastra-alias-2")]
    assert len(alias_cmd) == 1, alias.stderr
    assert _run(alias_cmd[0], cwd).returncode == 0
    assert not list(cwd.iterdir())


def test_name_placeholder_and_refresh_refusals_run_rooted(tmp_path):
    project = _project(tmp_path)
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    underivable = _cli(["prepare", "--project-root", str(project),
                        "--source", "https://127.0.0.1/"], cwd)
    assert underivable.returncode == 2
    assert "pass --name" not in underivable.stderr
    command = next((c for c in _commands(underivable.stderr)
                    if _anchored(c, project, " prepare ", "--name '<display name>'")),
                   "")
    assert command, underivable.stderr
    concrete = command.replace("'<display name>'", "'Loopback'")
    assert _run(concrete, cwd).returncode == 0
    assert (project / "docs" / "research" / "external" /
            "loopback" / "context.md").is_file()
    machine = _cli(["prepare", "--project-root", str(project),
                    "--source", "https://127.0.0.1/", "--json"], cwd)
    payload = json.loads(machine.stdout)
    assert machine.returncode == 2
    assert any(_anchored(c, project, " prepare ")
               for c in _commands(payload["error"]))

    draft = _cli(["refresh", "--project-root", str(project),
                  "--slug", "loopback"], cwd)
    assert draft.returncode == 2 and "still a draft" in draft.stderr
    assert "complete and finalize it instead of refreshing it" not in draft.stderr
    finalize = [c for c in _commands(draft.stderr)
                if _anchored(c, project, " finalize ", "--slug loopback")]
    assert len(finalize) == 1, draft.stderr
    _complete(project, name="Loopback", slug="loopback")
    assert _run(finalize[0], cwd).returncode == 0

    assert _cli(["finalize", "--project-root", str(project),
                 "--slug", "loopback"], cwd).returncode == 0
    assert _cli(["refresh", "--project-root", str(project),
                 "--slug", "loopback"], cwd).returncode == 0
    active = _cli(["refresh", "--project-root", str(project),
                   "--slug", "loopback"], cwd)
    assert active.returncode == 2
    assert "finalize or discard it instead of restarting the pass" not in active.stderr
    commands = _commands(active.stderr)
    assert any(_anchored(c, project, " finalize ", "--slug loopback") for c in commands)
    discard = next((c for c in commands if _anchored(
        c, project, " discard ", "--slug loopback", "--force")), "")
    assert discard
    archived = _run(discard, cwd)
    assert archived.returncode == 0 and "Archived" in archived.stdout
    missing = _cli(["refresh", "--project-root", str(project),
                    "--slug", "ghost"], cwd)
    assert missing.returncode == 2 and "no entry to refresh" in missing.stderr
    assert not _commands(missing.stdout + missing.stderr)
    assert not list(cwd.iterdir())


def test_superseded_and_spaces_round_trip(tmp_path):
    project = _project(tmp_path / "my workspace")
    cwd = tmp_path / "other place"
    cwd.mkdir()
    tool = _tool()
    tool.prepare(project, URL, name="Mastra")
    old = _complete(project, name="Mastra", slug="mastra")
    assert tool.finalize(project, "mastra")["ok"] is True
    tool.prepare(project, "https://guide.example/docs", name="Guide")
    _complete(project, name="Guide", slug="guide")
    assert tool.finalize(project, "guide")["ok"] is True
    text = old.read_text(encoding="utf-8").replace(
        "- **Status:** reviewed", "- **Status:** superseded", 1)
    old.write_text(text + "\n- **Superseded by:** guide\n", encoding="utf-8")

    refused = _cli(["refresh", "--project-root", "my workspace/project",
                    "--slug", "mastra"], tmp_path)
    assert refused.returncode == 2 and "superseded" in refused.stderr
    assert " --project-root my workspace/project " not in refused.stderr
    refresh = [c for c in _commands(refused.stderr)
               if _anchored(c, project, " refresh ", "--slug guide")]
    assert len(refresh) == 1, refused.stderr
    assert _run(refresh[0], cwd).returncode == 0

    old.write_text(old.read_text(encoding="utf-8").replace(
        "Superseded by:** guide", "Superseded by:** ghost"), encoding="utf-8")
    dangling = _cli(["refresh", "--project-root", str(project),
                     "--slug", "mastra"], cwd)
    assert dangling.returncode == 2
    check = [c for c in _commands(dangling.stderr)
             if _anchored(c, project, " check")]
    assert len(check) == 1, dangling.stderr
    checked = _run(check[0], cwd)
    assert checked.returncode == 0
    assert "does not name a registered entry" in checked.stdout
    assert not list(cwd.iterdir())
