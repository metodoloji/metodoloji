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
