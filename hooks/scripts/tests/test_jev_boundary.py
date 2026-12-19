"""Repository boundaries for the optional Jev runtime (§16).

The plugin must stay offline: one module owns the network client, and the
runtime state it can write is ignored by git.
"""

from __future__ import annotations

import pathlib
import re
import subprocess

PLUGIN = pathlib.Path(__file__).resolve().parents[3]
HOOKS = PLUGIN / "hooks"
NETWORK_IMPORT = re.compile(
    r"^\s*(?:import|from)\s+"
    r"(requests|httpx|aiohttp|urllib3|urllib\.request|urllib\.error|"
    r"http\.client|socket)\b")
IGNORED_STATE = (
    ".metodoloji/jev-key",
    ".metodoloji/jev-cache/entry.json",
    ".metodoloji/jev-budget.json",
    ".metodoloji/jev-state.json",
)


def test_only_the_runtime_imports_a_network_client():
    offenders = []
    for path in HOOKS.rglob("*.py"):
        if "tests" in path.parts or path.name == "jev_runtime.py":
            continue
        for number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), 1):
            if NETWORK_IMPORT.match(line):
                offenders.append(f"{path.relative_to(PLUGIN)}:{number}: {line.strip()}")
    assert offenders == [], "network client imported outside jev_runtime.py:\n" + \
        "\n".join(offenders)


def test_runtime_state_is_gitignored():
    missing = []
    for path in IGNORED_STATE:
        proc = subprocess.run(["git", "check-ignore", "-q", path],
                              cwd=PLUGIN, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
        if proc.returncode != 0:
            missing.append(path)
    assert missing == [], "not ignored by git: " + ", ".join(missing)


def test_skill_jev_instructions_point_at_plugin_guide():
    """Agent-facing skill steps must not send the agent to a project guide."""
    jev_mention = re.compile(r"\bjev\b|JEV\.md", re.IGNORECASE)
    offenders = []
    for root in (PLUGIN / "skills", PLUGIN / "commands"):
        for path in root.rglob("*.md"):
            rel = path.relative_to(PLUGIN).as_posix()
            text = path.read_text(encoding="utf-8")
            if not jev_mention.search(text):
                continue
            if "{metodoloji-root}/docs/JEV.md" not in text:
                offenders.append(f"{rel}: missing plugin guide path")
            for match in re.finditer(r"docs/JEV\.md", text):
                prefix = text[max(0, match.start() - len("{metodoloji-root}/")):
                              match.start()]
                if prefix != "{metodoloji-root}/":
                    offenders.append(f"{rel}: points at non-plugin docs/JEV.md")
    assert offenders == [], "stale Jev guide paths in skills:\n" + "\n".join(offenders)


CALL_SITES = {
    "skills/research-experiment/SKILL.md":
        ("record-preflight", "jev.py check-record"),
    "skills/code-review/steps/step-03-triage.md":
        ("review-second-opinion", "jev.py review"),
    "skills/code-review/steps/step-04-present.md":
        ("deferred-dedupe", "jev.py dedupe"),
    "skills/eval-runner/SKILL.md":
        ("eval-grading", "jev.py grade"),
}


def test_jev_call_sites_cannot_be_marked_optional():
    """An enabled surface is a required workflow call site, not an optional extra."""
    for rel, (surface, command) in CALL_SITES.items():
        text = (PLUGIN / rel).read_text(encoding="utf-8")
        lowered = text.lower()
        assert surface in text, f"{rel}: missing surface {surface}"
        assert command in text, f"{rel}: missing command {command}"
        assert "required when active" in lowered, \
            f"{rel}: must state the call site is required when active"
        assert "{metodoloji-root}/docs/JEV.md" in text, \
            f"{rel}: missing plugin guide path"
        for stale in ("optional second opinion", "optional jev pre-pass",
                      "optional semantic pre-flight",
                      "optional duplicate check"):
            assert stale not in lowered, f"{rel}: still says {stale!r}"


def test_operator_guide_maps_active_surfaces_to_required_call_sites():
    guide = (PLUGIN / "docs" / "JEV.md").read_text(encoding="utf-8")
    assert "advisory" in guide.lower() and "required workflow" in guide.lower()
    for rel in CALL_SITES:
        assert rel in guide, f"guide does not name call site {rel}"
    for surface in ("record-preflight", "review-second-opinion",
                    "deferred-dedupe", "eval-grading"):
        assert surface in guide


def test_active_contract_docs_do_not_call_sites_optional():
    """Guide, README and implementation plan agree with the active-call contract."""
    guide = (PLUGIN / "docs" / "JEV.md").read_text(encoding="utf-8")
    readme = (PLUGIN / "README.md").read_text(encoding="utf-8")
    plan = (PLUGIN / "docs" / "specs" / "spec-jev-integration" /
            "implementation.md").read_text(encoding="utf-8")
    lowered_guide = guide.lower()
    for stale in ("optional semantic review", "optional\ntool you run by hand",
                  "optional pre-pass", "available (opt-in) |"):
        assert stale not in lowered_guide, f"docs/JEV.md still says {stale!r}"
    assert "required call site when listed" in lowered_guide
    assert "required-when-active pre-pass" in lowered_guide
    assert "optional jev review" not in readme.lower()
    assert "call site is required" in readme.lower()
    assert "makes the call optional" not in plan.lower()
    assert "it is optional" not in plan.lower()
    assert "optional pre-flight subsection" not in plan.lower()
    assert "makes the call required when the surface is active" in \
        " ".join(plan.lower().split())
    for rel, text in (("config.toml", (PLUGIN / "config.toml").read_text(encoding="utf-8")),
                      ("docs/config.toml", (PLUGIN / "docs" / "config.toml").read_text(encoding="utf-8"))):
        lowered = text.lower()
        assert "optional semantic review" not in lowered, f"{rel}: still optional"
        assert "call site is required" in lowered, f"{rel}: missing required call site"
    assert "optional semantic review" not in plan.lower()
    assert "optional tool" not in plan.lower()
    assert "whose listed call sites are required" in plan.lower()
