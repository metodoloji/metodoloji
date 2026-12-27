"""User-facing workflow notices — the human channel (E-175).

Every workflow surface used to speak to the model: `advisory.peek` is injected
into the session context, every CLI command prints JSON to the agent, and the
Stop report rides `additionalContext`. The person driving the session saw none
of it, so a run could advance stage by stage with nobody at the keyboard
knowing — reported 2026-11-16 on a real project.

This module renders the same computed position as ONE bounded line for the
harness's user channel (`systemMessage`). It is read-only and fail-open exactly
like `advisory`: it never writes state, never advances a stage, and any failure
yields "" so the session opens as before. The text is a fixed template; only
the position is interpolated, and it follows `core.communication_language`.
"""

from __future__ import annotations

import importlib.util
import pathlib

from . import advisory

# A status line, not a report: one screen line, clipped by construction.
MAX_CHARS = 300

_TEMPLATES = {
    "session": {
        "tr": "Metodoloji zinciri — {position}",
        "en": "Methodology chain — {position}",
    },
    # Neutral, because the same channel carries a block or a refusal: the line
    # must describe the position, never claim an advance that did not happen.
    "turn": {
        "tr": "Zincir — {position}",
        "en": "Chain — {position}",
    },
    "stop": {
        "tr": "Zincir durumu — {position}",
        "en": "Chain status — {position}",
    },
}


def _language(project_root: str) -> str:
    """`tr` when the project speaks Turkish, else `en` (fail-open)."""
    try:
        path = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "resolve_config.py"
        spec = importlib.util.spec_from_file_location("_notice_resolve_config", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        core = module.resolve(
            project_root, keys=["core.communication_language"])
        value = str(core.get("core.communication_language") or "")
    except Exception:
        return "en"
    return "tr" if value.strip().lower().startswith("turk") else "en"


def _bounded_line(kind: str, project_root: str, position: str) -> str:
    if not position:
        return ""
    text = _TEMPLATES[kind][_language(project_root)].format(position=position)
    text = " ".join(text.split())
    return text if len(text) <= MAX_CHARS else text[: MAX_CHARS - 1].rstrip() + "…"


def _line(kind: str, project_root: str) -> str:
    return _bounded_line(kind, project_root,
                         advisory.peek(project_root, limit=1))


def _reconcile_position(result) -> str:
    """Position text for a reconcile result that ended every run it advanced.

    `advisory.peek` skips completed runs, so a cascade that finishes the only
    open run left the turn edge silent (E-534): the model got the advance in
    `additionalContext` while the human saw nothing. Derive the completed
    position from the reconcile's own transition rows instead.
    """
    if not isinstance(result, dict):
        return ""
    advanced = [row for row in (result.get("advanced") or [])
                if isinstance(row, dict)]
    finished = [row for row in advanced
                if row.get("status") == "completed" or row.get("next") is None]
    if not finished:
        return ""
    by_slug: dict[str, list[str]] = {}
    for row in advanced:
        slug = str(row.get("slug") or "")
        stage = row.get("stage")
        if not slug or not stage:
            continue
        chain = by_slug.setdefault(slug, [])
        if not chain:
            chain.append(str(stage))
        nxt = row.get("next")
        if nxt:
            chain.append(str(nxt))
        elif row.get("status") == "completed":
            chain.append("completed")
    parts = []
    for slug, chain in by_slug.items():
        if chain and chain[-1] != "completed":
            continue
        parts.append(f"workflow '{slug}' completed ({' -> '.join(chain)})")
    return "; ".join(parts)


def session_line(project_root: str) -> str:
    """The position at session start — "" when nothing is running."""
    return _line("session", project_root)


def turn_line(project_root: str, result=None) -> str:
    """The position after a kernel mutation — "" when nothing is running.

    `result` (a reconciler payload) lets a mutation that COMPLETED the last
    open run still produce a turn line; without it the line is advisory-only.
    A completed run named by `result` is announced even when another run is
    still active (or refused), so its completion is never hidden by the
    advisory position of a sibling run (E-544).
    """
    active = advisory.peek(project_root, limit=1)
    completed = (_reconcile_position(result)
                 if result is not None else "")
    if completed and active:
        position = f"{completed}; {active}"
    else:
        position = completed or active
    return _bounded_line("turn", project_root, position)


def stop_line(project_root: str) -> str:
    """The position at session close — "" when nothing is running."""
    return _line("stop", project_root)
