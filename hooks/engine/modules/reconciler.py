"""Workflow reconciler — deterministic PostToolUse bridge to the workflow kernel.

Moves routine run lifecycle steps (auto-adopting in-flight stories and
auto-advancing artifact-verified stages) out of model instructions into a
fail-open hook module. Every exception yields an empty dict / "" so a broken
kernel or unreadable tree never wedges a tool call.

Command-evidenced stages (`evidence.kind == "command"`) are deliberately
excluded from auto-advance: PostToolUse runs inside a 2-second timeout, and
running gate commands belongs to the explicit kernel CLI or higher-budget
edges.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import os
import pathlib
import posixpath
import re
import sys
from typing import Any

# In-flight story statuses eligible for auto-adoption (shared with audit._workflow_offer).
OFFER_STATUSES = ("in-progress", "review")

_WORKFLOW_CLI_CACHE: tuple[str, Any] | None = None


def _plugin_root() -> pathlib.Path:
    """Resolve the plugin root from this file's location (never guessed)."""
    return pathlib.Path(__file__).resolve().parents[3]


def _load_workflow_kernel():
    """Lazily import (engine, evidence, spec, store) from hooks.workflow.

    Returns None when the kernel tree cannot be reached (fail-open).
    """
    try:
        plugin_root = str(_plugin_root())
        if plugin_root not in sys.path:
            sys.path.insert(0, plugin_root)
        from hooks.workflow import engine, evidence, spec, store
        return engine, evidence, spec, store
    except Exception:
        return None


def _load_workflow_cli():
    """Lazily load hooks/scripts/workflow.py to reuse its `_adopt` helper."""
    global _WORKFLOW_CLI_CACHE
    try:
        cli_path = _plugin_root() / "hooks" / "scripts" / "workflow.py"
        if not cli_path.is_file():
            return None
        key = str(cli_path)
        if _WORKFLOW_CLI_CACHE is not None and _WORKFLOW_CLI_CACHE[0] == key:
            return _WORKFLOW_CLI_CACHE[1]
        plugin_root = str(_plugin_root())
        if plugin_root not in sys.path:
            sys.path.insert(0, plugin_root)
        mod_spec = importlib.util.spec_from_file_location("_reconciler_workflow_cli", cli_path)
        if mod_spec is None or mod_spec.loader is None:
            return None
        module = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(module)
        _WORKFLOW_CLI_CACHE = (key, module)
        return module
    except Exception:
        return None


def is_record_target(path: str) -> bool:
    """True when `path` names a story record or a chain record (E/IR/SP/S/QR/PR)."""
    if not path:
        return False
    normed = str(path).replace("\\", "/")
    base = normed.rsplit("/", 1)[-1]
    if not base or base.startswith("_") or not base.lower().endswith(".md"):
        return False
    try:
        from . import state as _state
        from .story_records import _is_story_file
        if _is_story_file(normed):
            return True
        stem = base[:-3]
        return bool(_state.record_id_of_stem(stem))
    except Exception:
        return False


_DRIVE_PREFIX_RE = re.compile(r"^[a-zA-Z]:/")


def _clean_path_text(value: Any) -> str:
    return str(value or "").strip().strip("\"'")


def _normalize_artifact_pattern(pattern: Any) -> str:
    """Root-contained, slash-normalized artifact pattern, or "" when unsafe."""
    raw = _clean_path_text(pattern).replace("\\", "/")
    if not raw or raw.startswith("/") or _DRIVE_PREFIX_RE.match(raw):
        return ""
    norm = posixpath.normpath(raw)
    if norm in ("", ".", "..") or norm.startswith("../"):
        return ""
    return norm


def _rel_inside(root: str, full: str) -> str:
    """`full` relative to `root` (forward slashes), or "" when outside."""
    try:
        root_abs = os.path.abspath(root).rstrip(os.sep) or os.sep
        full_abs = os.path.abspath(full)
        if full_abs == root_abs:
            return ""
        prefix = root_abs if root_abs.endswith(os.sep) else root_abs + os.sep
        if full_abs.startswith(prefix):
            return full_abs[len(prefix):].replace(os.sep, "/")
    except Exception:
        pass
    return ""


def _target_rel_candidates(
    project_root: str, target: Any, *, cwd: str | None = None
) -> list[str]:
    """Project-relative spellings a written target may have (root and cwd)."""
    raw = _clean_path_text(target)
    if not raw:
        return []
    out: list[str] = []

    def add(rel: str) -> None:
        rel = str(rel or "").replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        rel = posixpath.normpath(rel)
        if not rel or rel in (".", "..") or rel.startswith("../"):
            return
        if rel.startswith("/") or _DRIVE_PREFIX_RE.match(rel):
            return
        if rel not in out:
            out.append(rel)

    raw_posix = raw.replace("\\", "/")
    if not raw_posix.startswith("/") and not _DRIVE_PREFIX_RE.match(raw_posix):
        add(raw_posix)

    bases = [str(project_root)]
    if cwd:
        bases.append(str(cwd))
    root_variants = [os.path.abspath(str(project_root)),
                     os.path.realpath(str(project_root))]
    for base in bases:
        is_abs = os.path.isabs(raw) or bool(_DRIVE_PREFIX_RE.match(raw_posix))
        full = raw if is_abs else os.path.join(base, raw)
        for root_variant in root_variants:
            rel = _rel_inside(root_variant, full)
            if rel:
                add(rel)
            try:
                rel_real = _rel_inside(root_variant, os.path.realpath(full))
            except Exception:
                rel_real = ""
            if rel_real:
                add(rel_real)
    return out


def _glob_match(path: str, pattern: str) -> bool:
    """Segment-aware glob match: `*` stays in a segment, `**` spans segments."""
    path_parts = [part for part in path.split("/") if part]
    pattern_parts = [part for part in pattern.split("/") if part]
    memo: dict[tuple[int, int], bool] = {}

    def match(pi: int, gi: int) -> bool:
        key = (pi, gi)
        if key in memo:
            return memo[key]
        if gi == len(pattern_parts):
            result = pi == len(path_parts)
        elif pattern_parts[gi] == "**":
            result = match(pi, gi + 1) or (
                pi < len(path_parts) and match(pi + 1, gi)
            )
        elif pi >= len(path_parts):
            result = False
        else:
            result = (
                fnmatch.fnmatchcase(path_parts[pi], pattern_parts[gi])
                and match(pi + 1, gi + 1)
            )
        memo[key] = result
        return result

    return match(0, 0)


def active_artifact_patterns(project_root: str) -> list[str]:
    """Current-stage artifact patterns of active runs (fail-open → [])."""
    kernel = _load_workflow_kernel()
    if kernel is None:
        return []
    engine, _evidence, spec_mod, store = kernel
    root = str(project_root)
    try:
        slugs = list(store.list_slugs(root))
    except Exception:
        return []
    patterns: list[str] = []
    for slug in slugs:
        try:
            state, run_spec = engine.load(root, slug)
            if not state or state.get("status") != "active" or not run_spec:
                continue
            current = state.get("current")
            stage = spec_mod.stage_by_id(run_spec, current) if current else None
            if not stage:
                continue
            ev = stage.get("evidence") or {}
            if ev.get("kind") != "artifact":
                continue
            pattern = _normalize_artifact_pattern(ev.get("path"))
            if pattern and pattern not in patterns:
                patterns.append(pattern)
        except Exception:
            continue
    return patterns


def matches_artifact_target(
    project_root: str,
    target_paths: Any,
    *,
    cwd: str | None = None,
) -> bool:
    """True when any written target matches an active run's artifact pattern."""
    try:
        patterns = active_artifact_patterns(project_root)
        if not patterns:
            return False
        targets = [target_paths] if isinstance(target_paths, str) else list(target_paths or [])
        for target in targets:
            for rel in _target_rel_candidates(project_root, target, cwd=cwd):
                for pattern in patterns:
                    if _glob_match(rel, pattern):
                        return True
    except Exception:
        return False
    return False


def is_reconcile_target(
    project_root: str,
    target_paths: Any,
    *,
    cwd: str | None = None,
) -> bool:
    """True when a written target may reconcile runs (record or active artifact).

    Examines EVERY target in a multi-path write and is fail-open: an invalid
    argument or a broken kernel never turns a hook call into an exception.
    """
    try:
        targets = [target_paths] if isinstance(target_paths, str) else list(target_paths or [])
        if any(is_record_target(str(target)) for target in targets):
            return True
        return matches_artifact_target(project_root, targets, cwd=cwd)
    except Exception:
        return False


def find_unadopted_stories(
    project_root: str,
    *,
    statuses: tuple[str, ...] = OFFER_STATUSES,
) -> list[tuple[str, str]]:
    """Return `[(unit_id, status), ...]` for in-flight stories with no workflow run.

    Shares the work-unit resolution contract (`story_quality._story_units`) with
    `audit._workflow_offer` and `workflow.py::_adopt`: a methodology record and
    the native story it mirrors are one unit, and a run under either id covers
    both. Fail-open: any import or IO error yields [].
    """
    kernel = _load_workflow_kernel()
    if kernel is None:
        return []
    _engine, _evidence, _spec, store = kernel
    try:
        from . import state as _state
        from .config import story_status
        from .story_quality import _story_units
    except Exception:
        return []
    root = str(project_root)
    try:
        runs = {
            _state.canonical_record_id(str(s)).lower()
            for s in store.list_slugs(root)
        }
    except Exception:
        return []
    rows: list[tuple[str, str]] = []
    try:
        units = _story_units(root)
        seen: set[str] = set()
        for path, text, sid, _is_record in units["entries"]:
            unit_id = units["unit_of"].get(sid.lower(), sid)
            unit = units["unit_entry"].get(unit_id.lower())
            status = story_status(unit[1]) if unit else story_status(text)
            if status not in statuses:
                continue
            unit_key = unit_id.lower()
            if unit_key in seen:
                continue
            unit_keys = {unit_key, sid.lower(), path.stem.lower()}
            unit_keys |= units["unit_ids"].get(unit_key, set())
            if any(key in runs for key in unit_keys):
                continue
            seen.add(unit_key)
            rows.append((unit_id, status))
    except Exception:
        return []
    return rows


def format_context(result: Any) -> str:
    """Extract the `additionalContext` text from a reconcile() result, or ""."""
    if not isinstance(result, dict):
        return ""
    return str(result.get("additionalContext") or "")


def _build_context(
    adopted: list[dict],
    advanced: list[dict],
    refusals: list[dict],
) -> str:
    parts: list[str] = []
    if adopted:
        names = ", ".join(
            f"{a['slug']} (tier {a['tier']})" if a.get("tier") is not None else str(a["slug"])
            for a in adopted
        )
        parts.append(f"Workflow auto-adopted: {names}.")
    if advanced:
        items = ", ".join(
            f"{a['slug']}: {a['stage']} -> {a['next'] or a['status']}"
            for a in advanced
        )
        parts.append(f"Workflow auto-advanced: {items}.")
    for ref in refusals:
        who = ref.get("slug") or ref.get("story") or "?"
        stage = ref.get("stage") or "?"
        err = ref.get("error") or "refused"
        parts.append(f"Workflow refusal ({who} @ {stage}): {err}")
    return " ".join(parts)


def reconcile(project_root: str) -> dict:
    """Reconcile workflow runs against story and artifact records on disk.

    (a) Auto-adopt in-flight stories without a run (when `workflow.auto_adopt`
        is `soft` or `hard`).
    (b) Auto-advance active runs whose current stage declares
        `evidence.kind == "artifact"` and whose predicate is satisfied (when
        `workflow.auto_advance` is `soft` or `hard`). Stages with `command`
        (or `note`/missing) evidence are skipped.

    Fail-open: returns `{}` on any top-level error or when nothing happened.
    """
    try:
        from .config import hook_gate_mode
        adopt_mode = hook_gate_mode("workflow.auto_adopt")
        advance_mode = hook_gate_mode("workflow.auto_advance")
        if adopt_mode == "off" and advance_mode == "off":
            return {}

        kernel = _load_workflow_kernel()
        if kernel is None:
            return {}
        engine, evidence_mod, spec_mod, store = kernel

        root = str(project_root)
        adopted: list[dict] = []
        advanced: list[dict] = []
        refusals: list[dict] = []

        # (a) Auto-adopt in-flight stories that have no run yet.
        if adopt_mode in ("soft", "hard"):
            unadopted = find_unadopted_stories(root, statuses=OFFER_STATUSES)
            if unadopted:
                wf_cli = _load_workflow_cli()
                if wf_cli is not None:
                    for sid, _status in unadopted:
                        try:
                            res = wf_cli._adopt(root, sid)
                        except Exception as exc:
                            refusals.append({
                                "story": sid,
                                "stage": "adopt",
                                "error": f"{type(exc).__name__}: {exc}",
                            })
                            continue
                        if isinstance(res, dict) and res.get("ok"):
                            adopted.append({
                                "story": res.get("story", sid),
                                "slug": res.get("slug", sid),
                                "tier": res.get("tier"),
                            })
                        elif isinstance(res, dict):
                            refusals.append({
                                "story": sid,
                                "stage": "adopt",
                                "error": str(res.get("error") or "adopt refused"),
                            })

        # (b) Auto-advance active runs whose current stage uses artifact evidence.
        if advance_mode in ("soft", "hard"):
            try:
                slugs = list(store.list_slugs(root))
            except Exception:
                slugs = []
            for slug in slugs:
                try:
                    state, run_spec = engine.load(root, slug)
                    if not state or state.get("status") != "active" or not run_spec:
                        continue
                    current = state.get("current")
                    # Cascade through consecutive satisfied artifact stages to a
                    # fixed point: one write can satisfy several stages' shared
                    # artifact predicate (e.g. every seo-visibility stage reads
                    # issues.md), and waiting for another write would leave the
                    # run parked on an already-satisfied stage. `visited` bounds
                    # cyclic specs (test -> apply -> test); command and non-artifact
                    # stages still end the pass.
                    visited: set[str] = set()
                    while current and current not in visited:
                        visited.add(current)
                        stage = spec_mod.stage_by_id(run_spec, current)
                        if not stage:
                            break
                        ev = stage.get("evidence") or {}
                        if ev.get("kind") != "artifact":
                            break
                        found, _detail = evidence_mod.artifact_matches(
                            root,
                            str(ev.get("path", "")),
                            [str(t) for t in (ev.get("contains") or [])],
                            ev.get("min", 1),
                            bounded=True,
                        )
                        if found is not True:
                            break
                        res = engine.complete(root, slug, current)
                        if isinstance(res, dict) and res.get("ok"):
                            advanced.append({
                                "slug": slug,
                                "stage": current,
                                "next": res.get("current"),
                                "status": res.get("status"),
                            })
                            if res.get("status") != "active":
                                break
                            current = res.get("current")
                            continue
                        if isinstance(res, dict):
                            refusals.append({
                                "slug": slug,
                                "stage": current,
                                "error": str(res.get("error") or "complete refused"),
                            })
                        break
                except Exception:
                    continue

        if not (adopted or advanced or refusals):
            return {}

        return {
            "adopted": adopted,
            "advanced": advanced,
            "refusals": refusals,
            "additionalContext": _build_context(adopted, advanced, refusals),
            "changed": bool(adopted or advanced),
        }
    except Exception:
        return {}
